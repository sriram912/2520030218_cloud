# Verification & Testing Documentation

This document records the comprehensive automated testing, cloud verification, and integration validation results for the **Cloud-Based Student Academic Management System**.

---

## 1. Automated Integration Unit Test Suite (19 Tests)

All 19 automated integration test cases are implemented across three test suites (`test_attendance.py`, `test_marks.py`, `test_assignments.py`) and executed against live application contexts.

### Module 1: Attendance Management Tests (`test_attendance.py`)

| Test ID | Test Method | Test Description | Expected Result | Actual Result | Status |
|:---:|---|---|---|---|:---:|
| **TC-ATT-01** | `test_01_faculty_course_selection` | Faculty queries assigned courses via API | HTTP 200, status: success, returns list of courses | HTTP 200, status: success, retrieved assigned course CS401 | **PASS** |
| **TC-ATT-02** | `test_02_student_list_appears_automatically` | Course selection auto-populates enrolled student roster | HTTP 200, returns enrolled students with roll number, name, section | HTTP 200, returned active student roster for course | **PASS** |
| **TC-ATT-03** | `test_03_save_attendance_in_mysql` | Faculty marks daily attendance (Present/Absent) | HTTP 200, records saved in MySQL `attendance_sessions` & `attendance_records` | HTTP 200, verified rows created in MySQL database | **PASS** |
| **TC-ATT-04** | `test_04_prevent_duplicate_records` | Resubmitting attendance on same date updates existing row | HTTP 200, updates existing record, 0 duplicate rows created | HTTP 200, row updated in-place without duplicate | **PASS** |
| **TC-ATT-05** | `test_05_student_views_attendance_percentage_and_warning` | Student queries attendance percentage & <75% warning | HTTP 200, calculates exact %, flags warning when < 75% | HTTP 200, accurately computed % and triggered debarment alert | **PASS** |

### Module 2: Internal Marks & Academic Performance Tests (`test_marks.py`)

| Test ID | Test Method | Test Description | Expected Result | Actual Result | Status |
|:---:|---|---|---|---|:---:|
| **TC-MRK-01** | `test_01_faculty_view_and_create_assessment` | Faculty views existing and creates new assessment | HTTP 201, creates assessment with maximum marks in MySQL | HTTP 201, assessment record verified in MySQL | **PASS** |
| **TC-MRK-02** | `test_02_faculty_enters_marks` | Faculty enters marks for enrolled students | HTTP 200, records stored in MySQL `marks` table | HTTP 200, marks verified in MySQL | **PASS** |
| **TC-MRK-03** | `test_03_faculty_updates_marks` | Faculty modifies existing marks score | HTTP 200, updates existing row without duplicate | HTTP 200, mark updated in-place | **PASS** |
| **TC-MRK-04** | `test_04_prevent_negative_and_excessive_marks` | Rejects negative scores or marks exceeding maximum | HTTP 400, validation error, database reject | HTTP 400, validation successfully prevented invalid scores | **PASS** |
| **TC-MRK-05** | `test_05_student_views_subject_wise_marks` | Student queries subject-wise marks breakdown | HTTP 200, returns assessments, max marks, obtained score | HTTP 200, complete breakdown returned | **PASS** |
| **TC-MRK-06** | `test_06_student_academic_summary_calculation` | Student dashboard computes total aggregate % | HTTP 200, accurate weighted aggregate percentage | HTTP 200, aggregate % accurately calculated | **PASS** |

### Module 3: Assignment & S3 Submission Tests (`test_assignments.py`)

| Test ID | Test Method | Test Description | Expected Result | Actual Result | Status |
|:---:|---|---|---|---|:---:|
| **TC-ASN-01** | `test_01_faculty_creates_assignment_with_instructions_upload` | Faculty creates assignment and uploads brief | HTTP 201, assignment created, file stored in S3/disk | HTTP 201, file key recorded in MySQL | **PASS** |
| **TC-ASN-02** | `test_02_student_downloads_assignment_instructions` | Student downloads instructions brief file | HTTP 200, returns binary file stream | HTTP 200, file downloaded successfully | **PASS** |
| **TC-ASN-03** | `test_03_student_uploads_completed_assignment` | Student uploads solution file (.zip) | HTTP 200, submission stored, recorded in MySQL | HTTP 200, submission stored with status | **PASS** |
| **TC-ASN-04** | `test_04_faculty_views_submissions` | Faculty reviews all submissions for an assignment | HTTP 200, returns student roster with submission status | HTTP 200, submission list returned | **PASS** |
| **TC-ASN-05** | `test_05_faculty_downloads_submission_file` | Faculty downloads completed student work | HTTP 200, returns binary stream of student file | HTTP 200, student solution downloaded | **PASS** |
| **TC-ASN-06** | `test_06_prevent_duplicate_submissions_resubmit_updates_row` | Student resubmission updates existing row | HTTP 200, updates file reference and timestamp | HTTP 200, updated in-place | **PASS** |
| **TC-ASN-07** | `test_07_automatic_late_submission_flagging` | Submissions uploaded after deadline flagged 'Late' | Status set to 'Late' automatically | Status verified as 'Late' | **PASS** |
| **TC-ASN-08** | `test_08_student_portal_views_pending_and_submitted_assignments` | Student queries pending vs completed coursework | HTTP 200, lists upcoming deadlines and submission status | HTTP 200, accurate coursework categorization | **PASS** |

---

## 2. Cloud Infrastructure & Live Deployment Verification

| Category | Verification Item | Target Resource | Evidence & Actual Output | Status |
|---|---|---|---|:---:|
| **Compute** | EC2 Systemd Services | `i-0ade72d3f783053b0` | `student-app.service: active`, `nginx.service: active`, `amazon-cloudwatch-agent: active` | **VERIFIED** |
| **Compute** | Python Runtime | EC2 Virtualenv | Python 3.12.16 with Gunicorn 27.0.1 (3 workers listening on 127.0.0.1:8000) | **VERIFIED** |
| **Database** | RDS MySQL Connectivity | `student-academic-mgmt-dev-mysql` | `status: healthy`, `database_connection: connected`, MySQL version: `8.0.46-eol-2-rds.20260908` | **VERIFIED** |
| **Database** | Table Counts | `student_academic_management` | All 11 tables verified with correct record counts | **VERIFIED** |
| **Storage** | S3 Bucket Configuration | `student-academic-mgmt-dev-storage-924084838125` | 100% Block Public Access enabled, SSE-AES256 encryption active, versioning enabled | **VERIFIED** |
| **Storage** | S3 File Integrity | S3 Bucket Objects | All 18 assignment and submission files verified with bit-for-bit SHA-256 checksums | **VERIFIED** |
| **Security** | Secrets Manager Auth | `student-academic-mgmt-dev-app-db-credentials` | IAM role `student-academic-mgmt-dev-app-server-role` retrieves credentials dynamically; zero hardcoded passwords | **VERIFIED** |
| **Monitoring**| CloudWatch Agent | EC2 Guest OS | `mem_used_percent` and `disk_used_percent` streamed every 60 seconds to `CWAgent` namespace | **VERIFIED** |
| **Monitoring**| CloudWatch Alarms | 5 Metric Alarms | All 5 alarms verified in **OK** state (High CPU, Low Memory, Low Disk, Status Check, RDS Storage) | **VERIFIED** |
| **Monitoring**| CloudWatch Dashboard | `StudentAcademicManagement-Dashboard` | 9 widgets verified and active | **VERIFIED** |
| **Monitoring**| CloudWatch Logs | Log Groups | Both log groups (`gunicorn-error` and `nginx-error`) enforce 14-day retention | **VERIFIED** |
| **Public Web**| Live Endpoint Response | `http://3.110.30.234/api/health` | HTTP 200 OK, response time 0.352s over public internet | **VERIFIED** |
