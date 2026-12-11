# AcademicCloud — Cloud-Based Student Academic Management System

A multi-user university ERP portal built with **Python Flask**, **Flask-SQLAlchemy**, **PyMySQL**, **MySQL 8.0**, and responsive **Bootstrap 5**, designed to run seamlessly locally or on cloud PaaS platforms (Render, Railway, AWS).

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/sriram912/2520030218_cloud)

- **Architecture Diagrams**: [Overall AWS & Application Architecture](documentation/final-report/architecture_diagrams/architecture_diagrams.md)
- **Database ER Diagram**: [11-Table Schema & Relationships](documentation/final-report/database_er_diagram/database_er_diagram.md)
- **Test Verification Matrix**: [Automated & Security Tests](documentation/final-report/testing_documentation/test_matrix.md)

---

## Quick Start on Windows (One-Command Execution)

Open PowerShell in the project folder (`c:\Users\sriram\OneDrive\Desktop\cloud`) and run:

```powershell
# Start the local MySQL check, activate .venv, launch Flask, and open browser
.\start_project.ps1
```

Additional helper scripts:
```powershell
# Check Python, MySQL service, database connectivity, and Flask status
.\check_project.ps1

# Safely stop the local Flask server without deleting any database data
.\stop_project.ps1

# Create a timestamped local MySQL backup with SHA256 checksum in backups/
.\backup_database.ps1
```

Once running, visit: **http://127.0.0.1:5000**

---

## Portal Roles & Features

### 1. Public Portal, Registration & Authentication
- **Landing Overview (`/`)**: University portal overview, live academic counts, and public course catalog.
- **Student Self-Registration (`/register`)**: Individual student onboarding (Full Name, University Email, Roll Number, Department, Program, Year, Section, Course selection) with atomic creation of `User(role='Student')`, `Student`, and `Enrollment` records.
- **Role-Based Sign In (`/login`)**: Unified sign-in with CSRF protection, session fixation defense, PBKDF2/scrypt password verification, and login attempt throttling.

### 2. Student Portal (`/student/dashboard`)
- Personalized welcome banner, student profile metadata, and notifications.
- Automatic **Faculty-Student Course Matching** via `Course.faculty_id` (shows `"Faculty assignment pending"` when unassigned).
- Self-enrollment in additional courses without duplicates.
- **Attendance (`/student/attendance`)**: Cumulative & subject-wise percentages, automatic `<75%` debarment warnings, classes-needed calculator, and session logs.
- **Internal Marks (`/student/marks`)**: Assessment scores, subject totals, cumulative percentages, and university letter grades.
- **Assignments (`/student/assignments`)**: Instruction brief downloads, deadline countdowns, coursework file uploads (`Submitted` vs `Late` auto-detection).
- **Profile (`/student/profile` / `/profile`)**: Update permitted details, upload profile avatar, and securely change password.

### 3. Faculty Portal (`/faculty/dashboard`)
- Scoped strictly to courses assigned to the logged-in faculty member (`Course.faculty_id`).
- Enrolled student roster with attendance, marks, and submission metrics.
- **Mark Attendance (`/faculty/attendance`)**: Record `Present`, `Absent`, `Late`, or `Excused` per student and date.
- **Enter Marks (`/faculty/marks`)**: Create course assessments and enter/update student marks with bounds validation.
- **Assignments (`/faculty/assignments`)**: Publish briefs with attachments and review/download student submissions.

### 4. Admin Console (`/admin/dashboard`)
- System-wide KPIs (Students, Faculty, Courses, Assignments, Attendance Avg, Marks Avg).
- **Faculty-Course Allocation**: Assign or unassign faculty members to any course.
- **Manage Enrollments**: Enroll or remove students across courses safely.
- **Account & Course Management**: Create faculty accounts, create new courses, activate/deactivate user accounts, and perform local password resets (never exposing password hashes).

---

## Local Password Recovery & Security Controls

- Public email password reset links are disabled for local/intranet safety.
- **Admin UI Reset**: Administrators can reset any Student or Faculty password via **Admin Dashboard -> User Directory -> Reset Password** (enforcing >=8 characters, uppercase, lowercase, and digit).
- **Local CLI Recovery**: Administrators with terminal access can run:
  ```powershell
  .\.venv\Scripts\flask.exe --app app.py reset-password <email> <new_password>
  ```
- **Security Hardening**: Public credential quick-fill buttons are removed from `/login`; `/api/stats` and `/api/debug/headers` require Admin authentication (with `/api/debug/headers` disabled when `IS_PRODUCTION=True`); uploaded profile avatars enforce a `2 MB` cap and PNG/JPEG magic-byte validation.

---

## Default Evaluation Accounts
*(Seed accounts from `database/schema.sql`; password for all seed accounts is `Password@123`)*

| Role | Email | Notes |
| :--- | :--- | :--- |
| **Student** | `alice.j@student.university.edu` | Enrolled in CS401 & CS302 |
| **Student** | `bob.w@student.university.edu` | Enrolled in CS401 & CS302 |
| **Faculty** | `rsmith@university.edu` | Teaches CS401 & CS302 |
| **Faculty** | `sjenkins@university.edu` | Teaches IT305 |
| **Admin** | `admin@university.edu` | Full university ERP governance |

---

## Manual Setup & Environment Configuration

1. Copy `.env.example` to `.env` and fill in your local MySQL 8.0 credentials (`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `SECRET_KEY`). Never commit or expose `.env`.
2. Initialize database schema using `database/schema.sql` and `database/migration_v2.sql` (or restore from `backups/student_academic_management_backup.sql`).
3. Create and activate local Python virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
4. Verify connectivity, backups, and isolated tests:
   ```powershell
   flask check-connection
   .\backup_database.ps1
   python -m unittest discover -p "test_*.py" -v
   ```
   *(All tests in `test_*.py` run against an isolated in-memory SQLite database and temporary upload directories so live MySQL records are never mutated, followed by a read-only local MySQL 8.0 connectivity smoke test.)*
5. Back up uploaded files (`assignments/`, `submissions/`, `profiles/`):
   ```powershell
   Compress-Archive -Path uploads\* -DestinationPath backups\uploads_backup.zip -Update
   ```

---

## Project Structure

```
cloud/
├── app.py                   # Flask application factory, auth, RBAC, and API/UI routes
├── config.py                # Local (.env) & optional AWS Secrets Manager / S3 config
├── models.py                # 11 SQLAlchemy ORM models
├── start_project.ps1        # One-command local startup + browser launch
├── stop_project.ps1         # Safe local server shutdown script
├── check_project.ps1        # Environment, MySQL, and server health check
├── backup_database.ps1      # Timestamped mysqldump backup + SHA256 checksum utility
├── test_helpers.py          # Isolated SQLite & temp-upload test fixture
├── requirements.txt         # Python dependencies
├── database/                # schema.sql and migration_v2.sql
├── backups/                 # Verified SQL & JSON database backups
├── static/css/portal.css    # Unified University ERP design system
├── templates/               # Role-based ERP HTML templates
├── uploads/                 # Local storage for assignments, submissions & profiles
├── test_attendance.py       # Attendance integration tests
├── test_marks.py            # Marks & grade integration tests
├── test_assignments.py      # Assignment upload/submission/download tests
└── test_portal_security.py  # Registration, auth, CSRF, RBAC & admin tests
```
