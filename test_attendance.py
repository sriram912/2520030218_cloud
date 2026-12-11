import unittest
import json
from datetime import datetime
from app import reset_rate_limiter
from models import db, AttendanceSession, AttendanceRecord
from test_helpers import IsolatedTestContext, login_as


def login_client(client, email, password="Password@123"):
    res, data = login_as(client, email, password)
    assert res.status_code == 200, f"Login failed for {email}: {res.data}"
    return data['csrf_token']


class AttendanceModuleTests(unittest.TestCase):
    """Isolated automated integration test suite for the Attendance Module with RBAC."""

    @classmethod
    def setUpClass(cls):
        cls.env = IsolatedTestContext()
        cls.app = cls.env.app

    @classmethod
    def tearDownClass(cls):
        cls.env.cleanup()

    def setUp(self):
        reset_rate_limiter()
        self.client = self.app.test_client()
        self.app_context = self.app.app_context()
        self.app_context.push()

    def tearDown(self):
        self.app_context.pop()

    def test_01_faculty_course_selection(self):
        """1. Test that Faculty can view and select assigned subjects."""
        login_client(self.client, 'rsmith@university.edu')
        response = self.client.get('/api/faculty/1/courses')
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['status'], 'success')
        self.assertGreater(len(data['courses']), 0)
        print(f"\n[PASS] Test 1: Faculty 1 courses retrieved: {[c['course_code'] for c in data['courses']]}")

    def test_02_student_list_appears_automatically(self):
        """2. Test that student list loads automatically for the selected course."""
        login_client(self.client, 'rsmith@university.edu')
        course_id = 1  # CS401
        response = self.client.get(f'/api/courses/{course_id}/students?date=2026-11-19')
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['status'], 'success')
        self.assertGreater(len(data['students']), 0)
        first_student = data['students'][0]
        for key in ('roll_number', 'name', 'section', 'status'):
            self.assertIn(key, first_student)
        print(f"[PASS] Test 2: Auto-loaded {len(data['students'])} students for {data['course']['course_code']}")

    def test_03_save_attendance_in_mysql(self):
        """3. Test marking Present/Absent and saving into MySQL."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        test_date = '2026-11-19'
        payload = {
            "course_id": 1,
            "attendance_date": test_date,
            "records": [
                {"student_id": 1, "status": "Present"},
                {"student_id": 2, "status": "Absent"}
            ]
        }
        response = self.client.post(
            '/api/attendance/submit',
            data=json.dumps(payload),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['records_saved'], 2)

        session_obj = AttendanceSession.query.filter_by(
            course_id=1,
            attendance_date=datetime.strptime(test_date, '%Y-%m-%d').date()
        ).first()
        self.assertIsNotNone(session_obj)
        rec1 = AttendanceRecord.query.filter_by(session_id=session_obj.session_id, student_id=1).first()
        rec2 = AttendanceRecord.query.filter_by(session_id=session_obj.session_id, student_id=2).first()
        self.assertEqual(rec1.attendance_status, 'Present')
        self.assertEqual(rec2.attendance_status, 'Absent')
        print(f"[PASS] Test 3: Saved session #{session_obj.session_id} and records in MySQL")

    def test_04_prevent_duplicate_records(self):
        """4. Test that resubmitting attendance updates existing records without duplicates."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        test_date = '2026-11-19'
        payload = {
            "course_id": 1,
            "attendance_date": test_date,
            "records": [
                {"student_id": 1, "status": "Present"},
                {"student_id": 2, "status": "Present"}
            ]
        }
        response = self.client.post(
            '/api/attendance/submit',
            data=json.dumps(payload),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(response.status_code, 200)

        sessions = AttendanceSession.query.filter_by(
            course_id=1,
            attendance_date=datetime.strptime(test_date, '%Y-%m-%d').date()
        ).all()
        self.assertEqual(len(sessions), 1)
        rec2 = AttendanceRecord.query.filter_by(session_id=sessions[0].session_id, student_id=2).first()
        self.assertEqual(rec2.attendance_status, 'Present')
        print("[PASS] Test 4: Duplicate prevention and record upsert verified in MySQL")

    def test_05_student_view_and_automatic_percentage_calculation(self):
        """5. Test that students can view their own attendance and calculated percentage."""
        login_client(self.client, 'alice.j@student.university.edu')
        response = self.client.get('/api/student/1/attendance')
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertEqual(data['status'], 'success')
        for c in data['courses']:
            total = c['total_sessions']
            attended = c['attended_sessions']
            expected_pct = round((attended / total * 100), 1) if total > 0 else 100.0
            self.assertEqual(c['percentage'], expected_pct)
        print("[PASS] Test 5: Student 1 attendance percentage calculation verified")

    def test_06_low_attendance_warning_below_75(self):
        """6. Test that students below 75% attendance receive warning flags."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        low_date = '2026-11-20'
        payload = {
            "course_id": 1,
            "attendance_date": low_date,
            "records": [
                {"student_id": 1, "status": "Present"},
                {"student_id": 2, "status": "Absent"}
            ]
        }
        self.client.post(
            '/api/attendance/submit',
            data=json.dumps(payload),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )

        # Log in as Student 2 (Bob) to view Bob's attendance
        login_client(self.client, 'bob.w@student.university.edu')
        response = self.client.get('/api/student/2/attendance')
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        cs401 = next((c for c in data['courses'] if c['course_code'] == 'CS401'), None)
        self.assertIsNotNone(cs401)
        if cs401['percentage'] < 75.0:
            self.assertTrue(cs401['below_threshold'])
            self.assertTrue(data['overall']['warning_active'])
        print(f"[PASS] Test 6: Low attendance check completed ({cs401['percentage']}%)")


if __name__ == '__main__':
    unittest.main()
