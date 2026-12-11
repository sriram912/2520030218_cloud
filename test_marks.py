import unittest
import json
from app import reset_rate_limiter
from models import db, Assessment, Mark
from test_helpers import IsolatedTestContext, login_as


def login_client(client, email, password="Password@123"):
    res, data = login_as(client, email, password)
    assert res.status_code == 200, f"Login failed for {email}: {res.data}"
    return data['csrf_token']


class MarksModuleTests(unittest.TestCase):
    """Isolated automated integration test suite for the Internal Marks Module with RBAC."""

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

    def test_01_faculty_view_and_create_assessment(self):
        """1. Test Faculty viewing and creating an assessment for CS401."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        course_id = 1
        get_res = self.client.get(f'/api/courses/{course_id}/assessments')
        self.assertEqual(get_res.status_code, 200)

        post_res = self.client.post(
            f'/api/courses/{course_id}/assessments',
            data=json.dumps({"assessment_name": "Internal Test 2", "maximum_marks": 40.0}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(post_res.status_code, 201)
        post_data = json.loads(post_res.data)
        self.assertIn('assessment_id', post_data['assessment'])
        # Duplicate assessment name on same course returns 409
        dup_res = self.client.post(
            f'/api/courses/{course_id}/assessments',
            data=json.dumps({"assessment_name": "internal test 2", "maximum_marks": 40.0}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(dup_res.status_code, 409)

        print(f"\n[PASS] Test 1: Created assessment #{post_data['assessment']['assessment_id']} & rejected duplicate")

    def test_02_faculty_enters_marks(self):
        """2. Test Faculty entering internal marks saved into MySQL."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        assessment = Assessment.query.filter_by(course_id=1).first()
        self.assertIsNotNone(assessment)

        res = self.client.post(
            f'/api/assessments/{assessment.assessment_id}/marks/save',
            data=json.dumps({
                "marks": [
                    {"student_id": 1, "obtained_marks": 45.0},
                    {"student_id": 2, "obtained_marks": 42.5}
                ]
            }),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 200)
        m1 = Mark.query.filter_by(assessment_id=assessment.assessment_id, student_id=1).first()
        self.assertEqual(float(m1.obtained_marks), 45.0)
        print(f"[PASS] Test 2: Saved marks in MySQL for Assessment #{assessment.assessment_id}")

    def test_03_faculty_updates_marks(self):
        """3. Test Faculty updating existing marks without creating duplicates."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        assessment = Assessment.query.filter_by(course_id=1).first()
        res = self.client.post(
            f'/api/assessments/{assessment.assessment_id}/marks/save',
            data=json.dumps({"marks": [{"student_id": 1, "obtained_marks": 48.5}]}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 200)
        m1 = Mark.query.filter_by(assessment_id=assessment.assessment_id, student_id=1).first()
        self.assertEqual(float(m1.obtained_marks), 48.5)
        self.assertEqual(Mark.query.filter_by(assessment_id=assessment.assessment_id, student_id=1).count(), 1)
        print("[PASS] Test 3: Marks update verified without duplicates")

    def test_04_marks_validation_bounds(self):
        """4. Test rejection of out-of-bounds marks."""
        csrf = login_client(self.client, 'rsmith@university.edu')
        assessment = Assessment.query.filter_by(course_id=1).first()
        max_allowed = float(assessment.maximum_marks)
        res = self.client.post(
            f'/api/assessments/{assessment.assessment_id}/marks/save',
            data=json.dumps({"marks": [{"student_id": 1, "obtained_marks": max_allowed + 10.0}]}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res.status_code, 400)
        res_neg = self.client.post(
            f'/api/assessments/{assessment.assessment_id}/marks/save',
            data=json.dumps({"marks": [{"student_id": 1, "obtained_marks": -5.0}]}),
            content_type='application/json',
            headers={'X-CSRF-Token': csrf}
        )
        self.assertEqual(res_neg.status_code, 400)
        print("[PASS] Test 4: Out-of-bounds marks rejected")

    def test_05_student_views_subject_wise_marks_and_percentages(self):
        """5. Test authenticated student viewing subject-wise marks and percentages."""
        login_client(self.client, 'alice.j@student.university.edu')
        res = self.client.get('/api/student/1/marks')
        self.assertEqual(res.status_code, 200)
        data = json.loads(res.data)
        overall = data['overall']
        if overall['total_maximum'] > 0:
            self.assertEqual(overall['percentage'], round((overall['total_obtained'] / overall['total_maximum']) * 100, 1))
        print("[PASS] Test 5: Student 1 marks and percentages verified")

    def test_06_ui_endpoints(self):
        """6. Test authenticated Web UI routes for faculty and student marks."""
        login_client(self.client, 'rsmith@university.edu')
        self.assertEqual(self.client.get('/faculty/marks').status_code, 200)
        login_client(self.client, 'alice.j@student.university.edu')
        self.assertEqual(self.client.get('/student/marks').status_code, 200)
        print("[PASS] Test 6: Marks UI routes render 200 OK")


if __name__ == '__main__':
    unittest.main()
