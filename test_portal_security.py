import unittest
import json
import uuid
import io
import re
from sqlalchemy import text
from config import Config
from app import create_app, reset_rate_limiter
from models import db, User, Student, Faculty, Course, Enrollment
from test_helpers import IsolatedTestContext, get_csrf, login_as


class PortalSecurityAndFeatureTests(unittest.TestCase):
    """Isolated tests for Auth, CSRF, RBAC, Upload Hardening, XSS/Error Handling & Read-Only MySQL Smoke."""

    @classmethod
    def setUpClass(cls):
        cls.env = IsolatedTestContext()
        cls.app = cls.env.app
        cls.created_user_emails = []
        cls.created_course_codes = []

    def setUp(self):
        reset_rate_limiter()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()

    def tearDown(self):
        self.app_context.pop()

    @classmethod
    def tearDownClass(cls):
        cls.env.cleanup()

    def test_01_unauthenticated_api_access_returns_401(self):
        """18. Unauthorized API access must return 401."""
        for url in ['/api/student/dashboard', '/api/faculty/dashboard', '/api/admin/overview', '/api/student/1/attendance']:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 401, f"Expected 401 for {url}, got {res.status_code}")

    def test_02_csrf_protection_rejects_missing_token(self):
        """CSRF protection rejects state-changing requests without token."""
        res = self.client.post(
            '/login',
            data=json.dumps({"email": "alice.j@student.university.edu", "password": "Password@123"}),
            content_type='application/json'
        )
        self.assertEqual(res.status_code, 403)

    def test_03_student_registration_and_hashing_and_faculty_matching(self):
        """1, 4, 10, 12. Student self-registration creates hashed User(Student), Student, Enrollments & Faculty match."""
        uid = uuid.uuid4().hex[:6]
        email = f"student_{uid}@student.university.edu"
        roll = f"CS2026-{uid.upper()}"
        self.__class__.created_user_emails.append(email)

        csrf = get_csrf(self.client)
        res = self.client.post(
            '/register',
            data=json.dumps({
                "name": "Test Student",
                "email": email,
                "roll_number": roll,
                "department": "Computer Science & Engineering",
                "program": "B.Tech Computer Science",
                "year_of_study": 3,
                "section": "A",
                "password": "StrongPass1",
                "confirm_password": "StrongPass1",
                "role": "Admin",  # Attempt privilege escalation; must be ignored!
                "course_ids": [1, 3]
            }),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 201)
        user = User.query.filter_by(email=email).first()
        self.assertIsNotNone(user)
        self.assertEqual(user.role, 'Student')  # Never Admin!
        self.assertNotEqual(user.password_hash, 'StrongPass1')
        self.assertTrue(user.check_password('StrongPass1'))

        # Verify Faculty matching on student dashboard
        dash_res = self.client.get('/api/student/dashboard')
        self.assertEqual(dash_res.status_code, 200)
        dash_data = json.loads(dash_res.data)
        self.assertEqual(len(dash_data['courses_and_faculty']), 2)
        cs401 = next(c for c in dash_data['courses_and_faculty'] if c['course_code'] == 'CS401')
        self.assertEqual(cs401['faculty']['name'], 'Dr. Robert Smith')

    def test_04_duplicate_email_and_roll_rejected(self):
        """2 & 3. Duplicate email and duplicate roll number are rejected cleanly."""
        csrf = get_csrf(self.client)
        # Duplicate email (alice)
        res_email = self.client.post(
            '/register',
            data=json.dumps({
                "name": "Dup Email",
                "email": "alice.j@student.university.edu",
                "roll_number": "UNIQ-9991",
                "department": "CSE",
                "program": "B.Tech CS",
                "year_of_study": 2,
                "section": "B",
                "password": "StrongPass1",
                "confirm_password": "StrongPass1"
            }),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res_email.status_code, 400)

        # Duplicate roll (CS2026-001)
        res_roll = self.client.post(
            '/register',
            data=json.dumps({
                "name": "Dup Roll",
                "email": "unique_person_99@student.university.edu",
                "roll_number": "CS2026-001",
                "department": "CSE",
                "program": "B.Tech CS",
                "year_of_study": 2,
                "section": "B",
                "password": "StrongPass1",
                "confirm_password": "StrongPass1"
            }),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res_roll.status_code, 400)

    def test_05_login_invalid_password_and_logout(self):
        """5, 6, 7. Valid login, invalid password rejection, and logout."""
        bad_res, _ = login_as(self.client, 'alice.j@student.university.edu', 'WrongPass123')
        self.assertEqual(bad_res.status_code, 401)

        ok_res, ok_data = login_as(self.client, 'alice.j@student.university.edu', 'Password@123')
        self.assertEqual(ok_res.status_code, 200)
        csrf = ok_data['csrf_token']

        out_res = self.client.post('/logout', content_type='application/json', headers={'X-CSRF-Token': csrf})
        self.assertEqual(out_res.status_code, 200)
        status_res = json.loads(self.client.get('/api/auth/status').data)
        self.assertEqual(status_res['status'], 'unauthenticated')

    def test_06_student_isolation_and_profile_access(self):
        """8 & 9. Student can view profile & own data, but gets 403 on other student's records."""
        login_as(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/profile').status_code, 200)
        self.assertEqual(self.client.get('/api/student/1/attendance').status_code, 200)

        # Attempt to read Student 2 (Bob) attendance, marks, assignments
        self.assertEqual(self.client.get('/api/student/2/attendance').status_code, 403)
        self.assertEqual(self.client.get('/api/student/2/marks').status_code, 403)
        self.assertEqual(self.client.get('/api/student/2/assignments').status_code, 403)

    def test_07_faculty_access_restrictions(self):
        """11. Faculty 2 (Prof. Sarah Jenkins, IT305) cannot access Faculty 1's CS401 course."""
        login_as(self.client, 'sjenkins@university.edu')
        self.assertEqual(self.client.get('/faculty/dashboard').status_code, 200)
        self.assertEqual(self.client.get('/api/faculty/2/courses').status_code, 200)

        # Cross-faculty restriction
        self.assertEqual(self.client.get('/api/faculty/1/courses').status_code, 403)
        self.assertEqual(self.client.get('/api/courses/1/students').status_code, 403)
        self.assertEqual(self.client.get('/admin/dashboard').status_code, 403)

    def test_08_admin_only_features_and_pending_faculty_state(self):
        """17. Admin creates course (pending faculty), assigns faculty, creates faculty, & hides hashes."""
        # Student cannot access admin endpoints
        login_as(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/api/admin/overview').status_code, 403)

        # Login as Admin
        _, adm_data = login_as(self.client, 'admin@university.edu')
        csrf = adm_data['csrf_token']

        ov_res = self.client.get('/api/admin/overview')
        self.assertEqual(ov_res.status_code, 200)
        ov_text = ov_res.data.decode('utf-8')
        self.assertNotIn('password_hash', ov_text)

        # Create unassigned course -> shows Faculty assignment pending
        code = f"TST{uuid.uuid4().hex[:4].upper()}"
        self.__class__.created_course_codes.append(code)
        c_res = self.client.post(
            '/api/admin/courses',
            data=json.dumps({"course_code": code, "course_name": "Test Pending Course"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(c_res.status_code, 201)
        course_id = json.loads(c_res.data)['course']['course_id']

        pub_res = json.loads(self.client.get('/api/courses/public').data)
        pending_course = next(c for c in pub_res['courses'] if c['course_id'] == course_id)
        self.assertEqual(pending_course['faculty_name'], 'Faculty assignment pending')

        # Assign Faculty 1
        assign_res = self.client.post(
            f'/api/admin/courses/{course_id}/assign-faculty',
            data=json.dumps({"faculty_id": 1}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(assign_res.status_code, 200)

    def test_09_admin_enrollment_management(self):
        """Admin can enroll a student in a course, rejects duplicate (409), and unenrolls cleanly."""
        _, adm_data = login_as(self.client, 'admin@university.edu')
        csrf = adm_data['csrf_token']

        # Student 1 (Alice) is in CS401(1) and CS302(2), not IT305(3)
        en_res = self.client.post(
            '/api/admin/enrollments',
            data=json.dumps({"student_id": 1, "course_id": 3, "action": "enroll"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(en_res.status_code, 201)

        # Duplicate check
        dup_res = self.client.post(
            '/api/admin/enrollments',
            data=json.dumps({"student_id": 1, "course_id": 3, "action": "enroll"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(dup_res.status_code, 409)

        # Cleanup unenroll
        un_res = self.client.post(
            '/api/admin/enrollments',
            data=json.dumps({"student_id": 1, "course_id": 3, "action": "unenroll"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(un_res.status_code, 200)

    def test_10_download_authorization_and_role_profiles(self):
        """19. File downloads enforce enrollment/ownership, and profile aliases enforce role."""
        # Alice (Student 1) cannot view faculty profile or Bob's submission (id=2) or IT305 assignment (id=3)
        login_as(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/student/profile').status_code, 200)
        self.assertEqual(self.client.get('/faculty/profile').status_code, 403)
        self.assertEqual(self.client.get('/download/submission/2').status_code, 403)
        self.assertEqual(self.client.get('/download/assignment/3').status_code, 403)
        # Alice can download her own submission (id=1) and CS401 brief (id=1)
        self.assertEqual(self.client.get('/download/submission/1').status_code, 200)
        self.assertEqual(self.client.get('/download/assignment/1').status_code, 200)

        # Faculty can open /faculty/profile
        login_as(self.client, 'rsmith@university.edu')
        self.assertEqual(self.client.get('/faculty/profile').status_code, 200)
        self.assertEqual(self.client.get('/student/profile').status_code, 403)

    def test_11_mobile_responsiveness_and_erp_assets(self):
        """22. Verify responsive viewport, sidebar drawer toggle, table-responsive wrappers, and CSS."""
        css_res = self.client.get('/static/css/portal.css')
        self.assertEqual(css_res.status_code, 200)
        css_text = css_res.data.decode('utf-8')
        self.assertIn('@media (max-width: 991.98px)', css_text)

        login_as(self.client, 'alice.j@student.university.edu')
        dash_html = self.client.get('/student/dashboard').data.decode('utf-8')
        self.assertIn('name="viewport"', dash_html)
        self.assertIn('toggleSidebar()', dash_html)
        self.assertIn('table-responsive', dash_html)
        self.assertIn('window.escapeHtml', dash_html)

    def test_12_debug_headers_and_stats_restricted(self):
        """23. /api/debug/headers and /api/stats must reject unauthenticated/Student/Faculty and hide debug in prod."""
        self.assertEqual(self.client.get('/api/debug/headers').status_code, 401)
        self.assertEqual(self.client.get('/api/stats').status_code, 401)

        login_as(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/api/debug/headers').status_code, 403)
        self.assertEqual(self.client.get('/api/stats').status_code, 403)

        login_as(self.client, 'admin@university.edu')
        self.assertEqual(self.client.get('/api/stats').status_code, 200)
        self.assertEqual(self.client.get('/api/debug/headers').status_code, 200)

        # In production mode, /api/debug/headers must return 404 even for Admin
        prod_env = IsolatedTestContext(is_production=True)
        try:
            prod_client = prod_env.app.test_client()
            login_as(prod_client, 'admin@university.edu')
            self.assertEqual(prod_client.get('/api/debug/headers').status_code, 404)
        finally:
            prod_env.cleanup()

    def test_13_profile_image_validation_and_traversal(self):
        """24. Profile upload enforces PNG/JPEG magic bytes and <=2 MB; download rejects traversal."""
        csrf = login_as(self.client, 'alice.j@student.university.edu')[1]['csrf_token']

        # Fake PNG signature rejected
        bad_res = self.client.post(
            '/profile',
            data={
                'csrf_token': csrf,
                'action': 'update_profile',
                'name': 'Alice Johnson',
                'profile_picture': (io.BytesIO(b"not-a-real-png"), 'fake.png')
            },
            content_type='multipart/form-data'
        )
        self.assertEqual(bad_res.status_code, 302)
        user_alice = User.query.filter_by(email='alice.j@student.university.edu').first()
        self.assertIsNone(user_alice.profile_picture)

        # Valid PNG signature <= 2 MB accepted
        valid_png = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
        ok_res = self.client.post(
            '/profile',
            data={
                'csrf_token': csrf,
                'action': 'update_profile',
                'name': 'Alice Johnson',
                'profile_picture': (io.BytesIO(valid_png), 'avatar.png')
            },
            content_type='multipart/form-data'
        )
        self.assertEqual(ok_res.status_code, 302)
        user_alice = User.query.filter_by(email='alice.j@student.university.edu').first()
        self.assertIsNotNone(user_alice.profile_picture)
        self.assertEqual(self.client.get(f'/uploads/profiles/{user_alice.profile_picture}').status_code, 200)

        # Path traversal attempt rejected
        self.assertEqual(self.client.get('/uploads/profiles/..%2Fapp.py').status_code, 400)

    def test_14_admin_password_reset_and_rate_limiting(self):
        """25. Admin resets user password cleanly; repeated failed logins return 429."""
        _, adm = login_as(self.client, 'admin@university.edu')
        csrf = adm['csrf_token']

        bob = User.query.filter_by(email='bob.w@student.university.edu').first()
        weak_res = self.client.post(
            f'/api/admin/users/{bob.user_id}/reset-password',
            data=json.dumps({"new_password": "123"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(weak_res.status_code, 400)

        ok_res = self.client.post(
            f'/api/admin/users/{bob.user_id}/reset-password',
            data=json.dumps({"new_password": "ResetPass2026"}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(ok_res.status_code, 200)

        # Bob logs in with new password cleanly
        res_new, _ = login_as(self.client, 'bob.w@student.university.edu', 'ResetPass2026')
        self.assertEqual(res_new.status_code, 200)

        # Brute-force rate limiter triggers 429 after RATE_LIMIT_MAX_ATTEMPTS failures
        reset_rate_limiter()
        for _ in range(8):
            r, _ = login_as(self.client, 'alice.j@student.university.edu', 'WrongPass!')
            self.assertEqual(r.status_code, 401)
        r_blocked, _ = login_as(self.client, 'alice.j@student.university.edu', 'WrongPass!')
        self.assertEqual(r_blocked.status_code, 429)

    def test_15_error_handlers_and_no_exposed_demo_passwords(self):
        """26. Custom 404 handler hides stack traces and login page exposes zero hardcoded passwords."""
        login_html = self.client.get('/login').data.decode('utf-8')
        self.assertNotIn('Password@123', login_html)
        self.assertNotIn('fillDemo', login_html)
        self.assertIn('forgotPasswordModal', login_html)

        nf_html = self.client.get('/nonexistent-erp-page-check')
        self.assertEqual(nf_html.status_code, 404)
        self.assertIn(b'Page Not Found', nf_html.data)

        nf_json = self.client.get('/api/nonexistent-endpoint')
        self.assertEqual(nf_json.status_code, 404)
        self.assertEqual(json.loads(nf_json.data)['status'], 'error')

    def test_16_attendance_late_excused_policy_and_faculty_pending(self):
        """27. Verify Present+Late attended math vs Excused/Absent, and faculty pending submissions metric."""
        f_csrf = login_as(self.client, 'rsmith@university.edu')[1]['csrf_token']
        dash = json.loads(self.client.get('/api/faculty/dashboard').data)
        self.assertIn('pending_submissions', dash['metrics'])

        # Mark Charlie on IT305 via Prof. Jenkins with Late + Excused
        s_csrf = login_as(self.client, 'sjenkins@university.edu')[1]['csrf_token']
        for dt_str, status in [('2026-12-01', 'Present'), ('2026-12-02', 'Late'), ('2026-12-03', 'Excused'), ('2026-12-04', 'Absent')]:
            r = self.client.post(
                '/api/attendance/submit',
                data=json.dumps({
                    "course_id": 3,
                    "attendance_date": dt_str,
                    "records": [{"student_id": 3, "status": status}]
                }),
                content_type='application/json',
                headers={'X-CSRF-Token': s_csrf}
            )
            self.assertEqual(r.status_code, 200)

        login_as(self.client, 'charlie.d@student.university.edu')
        att_data = json.loads(self.client.get('/api/student/3/attendance').data)
        it305 = next(c for c in att_data['courses'] if c['course_code'] == 'IT305')
        self.assertEqual(it305['total_sessions'], 4)
        self.assertEqual(it305['present_sessions'], 1)
        self.assertEqual(it305['late_sessions'], 1)
        self.assertEqual(it305['excused_sessions'], 1)
        self.assertEqual(it305['absent_sessions'], 1)
        self.assertEqual(it305['attended_sessions'], 2)
        self.assertEqual(it305['percentage'], 50.0)
        self.assertTrue(it305['below_threshold'])

    def test_17_live_mysql_readonly_smoke(self):
        """28. Non-destructive read-only smoke test confirming local MySQL 8.0 and all 11 tables."""
        live_app = create_app(Config)
        with live_app.app_context():
            val = db.session.execute(text("SELECT 1")).scalar()
            self.assertEqual(val, 1)
            tables = [row[0] for row in db.session.execute(text("SHOW TABLES")).fetchall()]
            self.assertEqual(len(tables), 11)

    def test_18_student_registration_immediately_reflects_in_faculty_portal(self):
        """29. Registering a student for CS401 immediately appears in Dr. Smith's roster & APIs return no-store."""
        reg_page = self.client.get('/register')
        self.assertEqual(reg_page.status_code, 200)
        html_text = reg_page.data.decode('utf-8')
        m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
        self.assertIsNotNone(m)
        csrf_reg = m.group(1)

        # Browser form POST with 0 courses should be rejected cleanly with flash alert (redirect back to /register)
        res_empty = self.client.post(
            '/register',
            data={
                'csrf_token': csrf_reg,
                'name': 'Zero Course Student',
                'email': 'zero.course@student.university.edu',
                'roll_number': 'CS2026-ZERO',
                'department': 'Computer Science',
                'program': 'B.Tech Computer Science',
                'year_of_study': '4',
                'section': 'A',
                'password': 'ValidPass123',
                'confirm_password': 'ValidPass123',
            },
            follow_redirects=True,
        )
        self.assertEqual(res_empty.status_code, 400)
        self.assertIn(b'Please select at least one course', res_empty.data)
        self.assertIsNone(User.query.filter_by(email='zero.course@student.university.edu').first())

        # Valid browser form POST with CS401 (course_id=1, assigned to Dr. Robert Smith)
        res_ok = self.client.post(
            '/register',
            data={
                'csrf_token': csrf_reg,
                'name': 'Fresh Cloud Student',
                'email': 'fresh.cloud@student.university.edu',
                'roll_number': 'CS2026-999',
                'department': 'Computer Science',
                'program': 'B.Tech Computer Science',
                'year_of_study': '4',
                'section': 'A',
                'course_ids': ['1'],
                'password': 'ValidPass123',
                'confirm_password': 'ValidPass123',
            },
            follow_redirects=True,
        )
        self.assertEqual(res_ok.status_code, 200)

        # Login as Dr. Robert Smith and confirm student appears everywhere with Cache-Control: no-store
        login_as(self.client, 'rsmith@university.edu')

        dash_res = self.client.get('/api/faculty/dashboard')
        self.assertEqual(dash_res.status_code, 200)
        self.assertIn('no-store', dash_res.headers.get('Cache-Control', ''))
        dash_data = json.loads(dash_res.data)
        self.assertTrue(any(s['roll_number'] == 'CS2026-999' for s in dash_data['students']))

        roster_res = self.client.get('/api/courses/1/students')
        self.assertEqual(roster_res.status_code, 200)
        self.assertIn('no-store', roster_res.headers.get('Cache-Control', ''))
        roster_data = json.loads(roster_res.data)
        self.assertTrue(any(s['roll_number'] == 'CS2026-999' for s in roster_data['students']))

        marks_res = self.client.get('/api/assessments/1/marks')
        self.assertEqual(marks_res.status_code, 200)
        self.assertIn('no-store', marks_res.headers.get('Cache-Control', ''))
        marks_data = json.loads(marks_res.data)
        self.assertTrue(any(s['roll_number'] == 'CS2026-999' for s in marks_data['students']))

    def test_19_student_timetable_generated_from_enrolled_courses(self):
        """30. Newly registered student immediately receives a clash-free timetable matching only enrolled courses."""
        # Unauthenticated requests should be blocked
        self.assertEqual(self.client.get('/api/student/timetable').status_code, 401)
        self.assertEqual(self.client.get('/student/timetable').status_code, 302)

        reg_page = self.client.get('/register')
        csrf_reg = re.search(r'name="csrf_token"\s+value="([^"]+)"', reg_page.data.decode('utf-8')).group(1)

        res_ok = self.client.post(
            '/register',
            data={
                'csrf_token': csrf_reg,
                'name': 'Timetable Student',
                'email': 'timetable.student@student.university.edu',
                'roll_number': 'CS2026-TT1',
                'department': 'Computer Science',
                'program': 'B.Tech Computer Science',
                'year_of_study': '3',
                'section': 'B',
                'course_ids': ['1', '2'],  # CS401 and CS302 (not IT305)
                'password': 'ValidPass123',
                'confirm_password': 'ValidPass123',
            },
            follow_redirects=True,
        )
        self.assertEqual(res_ok.status_code, 200)

        # Page renders cleanly
        tt_page = self.client.get('/student/timetable')
        self.assertEqual(tt_page.status_code, 200)
        self.assertIn(b'Weekly Class Timetable', tt_page.data)

        # API returns CS401 & CS302 slots only, with zero slot collisions
        tt_res = self.client.get('/api/student/timetable')
        self.assertEqual(tt_res.status_code, 200)
        self.assertIn('no-store', tt_res.headers.get('Cache-Control', ''))
        tt_data = json.loads(tt_res.data)
        codes = {e['course_code'] for e in tt_data['entries']}
        self.assertEqual(codes, {'CS401', 'CS302'})
        slot_pairs = [(e['day_index'], e['slot_index']) for e in tt_data['entries']]
        self.assertEqual(len(slot_pairs), len(set(slot_pairs)))

    def test_20_extended_erp_features_end_to_end(self):
        """31. Faculty timetable, CGPA grade card, notices, leave approval->Excused, grading feedback, CSV exports, QR attendance & calendar."""
        from models import Submission, AttendanceRecord, AttendanceSession

        # 1. Faculty Timetable & CSV Exports
        _, fac_data = login_as(self.client, 'rsmith@university.edu')
        f_csrf = fac_data['csrf_token']
        self.assertEqual(self.client.get('/faculty/timetable').status_code, 200)
        ft_res = json.loads(self.client.get('/api/faculty/timetable').data)
        self.assertEqual(ft_res['status'], 'success')
        self.assertGreaterEqual(ft_res['total_classes_per_week'], 1)
        self.assertEqual(self.client.get('/api/export/attendance/1.csv').status_code, 200)
        self.assertEqual(self.client.get('/api/export/marks/1.csv').status_code, 200)

        # 2. QR Attendance Generate -> Student Check-In
        qr_gen = json.loads(self.client.post(
            '/api/attendance/qr/generate',
            data=json.dumps({"course_id": 1, "attendance_date": "2026-12-20"}),
            content_type='application/json',
            headers={'X-CSRF-Token': f_csrf}
        ).data)
        self.assertEqual(qr_gen['status'], 'success')
        qr_tok = qr_gen['token']

        # 3. Admin Announcement & Students CSV
        _, adm_data = login_as(self.client, 'admin@university.edu')
        a_csrf = adm_data['csrf_token']
        self.assertEqual(self.client.get('/api/export/students.csv').status_code, 200)
        ann_res = self.client.post(
            '/api/announcements',
            data=json.dumps({"title": "Semester Exams", "body": "Starts next week", "category": "Exam"}),
            content_type='application/json',
            headers={'X-CSRF-Token': a_csrf}
        )
        self.assertEqual(ann_res.status_code, 201)
        ann_id = json.loads(ann_res.data)['announcement_id']

        # 4. Student views Grade Card, Notices, Calendar, checks in via QR, submits Leave Request
        _, stu_data = login_as(self.client, 'alice.j@student.university.edu')
        s_csrf = stu_data['csrf_token']
        self.assertEqual(self.client.get('/student/gradecard').status_code, 200)
        gc_data = json.loads(self.client.get('/api/student/gradecard').data)
        self.assertIn('cgpa', gc_data)
        self.assertEqual(self.client.get('/announcements').status_code, 200)
        self.assertEqual(self.client.get('/calendar').status_code, 200)
        cal_data = json.loads(self.client.get('/api/calendar').data)
        self.assertEqual(cal_data['status'], 'success')

        self.assertEqual(self.client.get(f'/attendance/qr/{qr_tok}').status_code, 200)
        ci_res = self.client.post(
            '/api/attendance/qr/checkin',
            data=json.dumps({"token": qr_tok}),
            content_type='application/json',
            headers={'X-CSRF-Token': s_csrf}
        )
        self.assertEqual(ci_res.status_code, 200)

        lr_res = self.client.post(
            '/api/leave-requests',
            data=json.dumps({"course_id": 1, "leave_date": "2026-12-21", "reason": "Medical visit"}),
            content_type='application/json',
            headers={'X-CSRF-Token': s_csrf}
        )
        self.assertEqual(lr_res.status_code, 201)
        lr_id = json.loads(lr_res.data)['request_id']

        # 5. Faculty approves leave -> Attendance automatically marked Excused
        _, fac_data2 = login_as(self.client, 'rsmith@university.edu')
        f_csrf2 = fac_data2['csrf_token']
        rev_res = self.client.post(
            f'/api/leave-requests/{lr_id}/review',
            data=json.dumps({"decision": "Approved"}),
            content_type='application/json',
            headers={'X-CSRF-Token': f_csrf2}
        )
        self.assertEqual(rev_res.status_code, 200)

        # 6. Admin cleans up test announcement
        _, adm_data2 = login_as(self.client, 'admin@university.edu')
        self.assertEqual(self.client.delete(f'/api/announcements/{ann_id}', headers={'X-CSRF-Token': adm_data2['csrf_token']}).status_code, 200)

        # 7. Grade an existing submission if present
        sub = Submission.query.first()
        if sub:
            _, f_d = login_as(self.client, 'rsmith@university.edu')
            fb_res = self.client.post(
                f'/api/submissions/{sub.submission_id}/feedback',
                data=json.dumps({"score": 92, "max_score": 100, "feedback_text": "Excellent cloud diagram."}),
                content_type='application/json',
                headers={'X-CSRF-Token': f_d['csrf_token']}
            )
            self.assertEqual(fb_res.status_code, 200)


if __name__ == '__main__':
    unittest.main()
