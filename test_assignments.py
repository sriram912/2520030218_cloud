import unittest
import json
import io
from datetime import datetime, timedelta
from app import reset_rate_limiter
from models import db, Assignment, Submission
from test_helpers import IsolatedTestContext, login_as


def login_client(client, email, password="Password@123"):
    res, data = login_as(client, email, password)
    assert res.status_code == 200, f"Login failed for {email}: {res.data}"
    return data['csrf_token']


class AssignmentModuleTests(unittest.TestCase):
    """Isolated automated integration test suite for the Assignment & Submission Module with RBAC."""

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

    def test_01_faculty_creates_assignment_with_instructions_upload(self):
        """1 & 2. Test Faculty creates an assignment with instructions upload."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        deadline = (datetime.now() + timedelta(days=7)).strftime('%Y-%m-%dT23:59')
        res = self.client.post(
            '/api/courses/1/assignments',
            data={
                'title': 'Containerization & Docker Lab',
                'description': 'Containerize a Flask application using Docker Compose.',
                'deadline': deadline,
                'instructions_file': (io.BytesIO(b"Docker assignment instructions."), 'lab4_docker_instructions.txt')
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 201)
        assign_id = json.loads(res.data)['assignment']['assignment_id']
        assign = db.session.get(Assignment, assign_id)
        self.assertIsNotNone(assign)
        self.assertIsNotNone(assign.file_location)
        print(f"\n[PASS] Test 1 & 2: Assignment #{assign_id} created")

    def test_02_student_downloads_assignment_instructions(self):
        """3. Test enrolled student downloading assignment instructions."""
        login_client(self.client, 'alice.j@student.university.edu')
        assign = Assignment.query.filter_by(course_id=1).filter(Assignment.file_location.isnot(None)).first()
        self.assertIsNotNone(assign)
        res = self.client.get(f'/download/assignment/{assign.assignment_id}')
        self.assertEqual(res.status_code, 200)
        self.assertGreater(len(res.data), 0)
        print(f"[PASS] Test 3: Downloaded instructions for Assignment #{assign.assignment_id}")

    def test_03_student_uploads_completed_assignment(self):
        """4. Test student uploading completed assignment solution."""
        csrf = login_client(self.client, 'alice.j@student.university.edu')
        assign = Assignment.query.filter_by(course_id=1).first()
        res = self.client.post(
            f'/api/assignments/{assign.assignment_id}/submit',
            data={
                'student_id': '1',
                'submission_file': (io.BytesIO(b"Student 1 Solution archive."), 'alice_solution.zip')
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 200)
        sub = Submission.query.filter_by(assignment_id=assign.assignment_id, student_id=1).first()
        self.assertIsNotNone(sub)
        print(f"[PASS] Test 4: Student 1 submission #{sub.submission_id} saved ({sub.status})")

    def test_04_faculty_views_submissions(self):
        """5. Test faculty viewing submissions for their assigned course."""
        login_client(self.client, 'rsmith@university.edu')
        assign = Assignment.query.filter_by(course_id=1).first()
        res = self.client.get(f'/api/assignments/{assign.assignment_id}/submissions')
        self.assertEqual(res.status_code, 200)
        data = json.loads(res.data)
        self.assertGreater(len(data['submissions']), 0)
        print(f"[PASS] Test 5: Faculty viewed {len(data['submissions'])} submissions")

    def test_05_student_views_pending_and_submitted_assignments_with_deadlines(self):
        """6 & 7. Test student viewing pending and submitted assignments."""
        login_client(self.client, 'alice.j@student.university.edu')
        res = self.client.get('/api/student/1/assignments')
        self.assertEqual(res.status_code, 200)
        data = json.loads(res.data)
        self.assertGreater(len(data['assignments']), 0)
        print("[PASS] Test 6 & 7: Student assignment categories verified")

    def test_06_duplicate_submission_upsert(self):
        """8. Test re-uploading updates existing submission without duplicates."""
        csrf = login_client(self.client, 'alice.j@student.university.edu')
        assign = Assignment.query.filter_by(course_id=1).first()
        res = self.client.post(
            f'/api/assignments/{assign.assignment_id}/submit',
            data={
                'student_id': '1',
                'submission_file': (io.BytesIO(b"Revision 2 solution."), 'alice_solution_rev2.zip')
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(Submission.query.filter_by(assignment_id=assign.assignment_id, student_id=1).count(), 1)
        print("[PASS] Test 8: Duplicate submission prevention verified")

    def test_07_ui_routes(self):
        """9. Test Web UI routes for faculty and student assignments."""
        login_client(self.client, 'rsmith@university.edu')
        self.assertEqual(self.client.get('/faculty/assignments').status_code, 200)
        login_client(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/student/assignments').status_code, 200)
        print("[PASS] Test 9: Assignment UI routes render 200 OK")

    def test_08_invalid_extension_and_late_submission(self):
        """10. Reject disallowed extensions (.exe) and tag submissions past deadline as Late."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        past_deadline = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%dT23:59')
        bad_res = self.client.post(
            '/api/courses/1/assignments',
            data={
                'title': 'Bad Upload',
                'description': 'Should fail extension check.',
                'deadline': past_deadline,
                'instructions_file': (io.BytesIO(b"MZ..."), 'payload.exe')
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(bad_res.status_code, 400)

        ok_res = self.client.post(
            '/api/courses/1/assignments',
            data={
                'title': 'Past Due Lab',
                'description': 'Past deadline test.',
                'deadline': past_deadline
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(ok_res.status_code, 201)
        late_assign_id = json.loads(ok_res.data)['assignment']['assignment_id']

        st_csrf = login_client(self.client, 'alice.j@student.university.edu')
        sub_res = self.client.post(
            f'/api/assignments/{late_assign_id}/submit',
            data={
                'student_id': '1',
                'submission_file': (io.BytesIO(b"late work"), 'late_work.pdf')
            },
            content_type='multipart/form-data',
            headers={'X-CSRF-Token': st_csrf}
        )
        self.assertEqual(sub_res.status_code, 200)
        self.assertEqual(json.loads(sub_res.data)['submission']['status'], 'Late')


if __name__ == '__main__':
    unittest.main()
