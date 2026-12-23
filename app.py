import os
import io
import re
import csv
import hmac
import time
import secrets
import mimetypes
from collections import defaultdict, deque
from datetime import datetime, timezone, date, timedelta
from functools import wraps
from urllib.parse import urlparse

import click
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from flask import (
    Flask, jsonify, render_template, request, send_file, Response,
    abort, session, redirect, url_for, flash, current_app
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from config import Config
from models import (
    db, User, Student, Faculty, Course,
    Enrollment, AttendanceSession, AttendanceRecord,
    Assessment, Mark, Assignment, Submission,
    Announcement, LeaveRequest, SubmissionFeedback, AttendanceToken
)

# Base upload directories
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_ASSIGNMENTS_DIR = os.path.join(BASE_DIR, 'uploads', 'assignments')
UPLOAD_SUBMISSIONS_DIR = os.path.join(BASE_DIR, 'uploads', 'submissions')
UPLOAD_PROFILES_DIR = os.path.join(BASE_DIR, 'uploads', 'profiles')
os.makedirs(UPLOAD_ASSIGNMENTS_DIR, exist_ok=True)
os.makedirs(UPLOAD_SUBMISSIONS_DIR, exist_ok=True)
os.makedirs(UPLOAD_PROFILES_DIR, exist_ok=True)

# File upload validation constraints
ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'txt', 'zip', 'tar.gz', 'png', 'jpg', 'jpeg'}
ALLOWED_IMAGE_EXTENSIONS = {'png', 'jpg', 'jpeg'}

# In-memory login rate limiter store: key -> deque of failure timestamps
_LOGIN_FAILURES = defaultdict(deque)
RATE_LIMIT_MAX_ATTEMPTS = 8
RATE_LIMIT_WINDOW_SECONDS = 120


def allowed_file(filename, allowed=ALLOWED_EXTENSIONS):
    if not filename or '.' not in filename:
        return False
    lower = filename.lower()
    if lower.endswith('.tar.gz') and 'tar.gz' in allowed:
        return True
    return lower.rsplit('.', 1)[1] in allowed


def get_s3_client():
    import boto3
    return boto3.client('s3', region_name=getattr(Config, 'S3_REGION', 'ap-south-1'))


def _get_local_upload_dir(folder_prefix):
    try:
        cfg = current_app.config
    except RuntimeError:
        cfg = {}
    if folder_prefix == 'assignments':
        path = cfg.get('UPLOAD_ASSIGNMENTS_DIR') or UPLOAD_ASSIGNMENTS_DIR
    elif folder_prefix == 'profiles':
        path = cfg.get('UPLOAD_PROFILES_DIR') or UPLOAD_PROFILES_DIR
    else:
        path = cfg.get('UPLOAD_SUBMISSIONS_DIR') or UPLOAD_SUBMISSIONS_DIR
    os.makedirs(path, exist_ok=True)
    return path


def safe_resolve_path(base_dir: str, filename: str) -> str:
    """Resolve a filename safely inside base_dir, rejecting path traversal."""
    clean_name = os.path.basename(filename or '')
    if not clean_name or clean_name in ('.', '..'):
        raise ValueError("Invalid filename.")
    real_base = os.path.realpath(base_dir)
    candidate = os.path.realpath(os.path.join(real_base, clean_name))
    if not candidate.startswith(real_base + os.sep):
        raise ValueError("Unsafe file path detected.")
    return candidate


def validate_profile_image(file_storage, max_bytes: int = 2 * 1024 * 1024):
    """Validate extension, <=2 MB limit, and PNG/JPEG magic bytes for avatars."""
    if not file_storage or not file_storage.filename:
        return False, "No image file provided."
    if not allowed_file(file_storage.filename, ALLOWED_IMAGE_EXTENSIONS):
        return False, "Profile picture must be a PNG or JPG image."

    sec_name = secure_filename(file_storage.filename)
    if not sec_name or '.' not in sec_name:
        return False, "Invalid profile image filename."

    file_storage.seek(0, os.SEEK_END)
    size = file_storage.tell()
    file_storage.seek(0)
    if size <= 0:
        return False, "Uploaded profile image is empty."
    if size > max_bytes:
        return False, "Profile picture must not exceed 2 MB."

    header = file_storage.read(16)
    file_storage.seek(0)
    ext = sec_name.rsplit('.', 1)[1].lower()
    if ext == 'png':
        if not header.startswith(b'\x89PNG\r\n\x1a\n'):
            return False, "Invalid PNG image signature."
    elif ext in ('jpg', 'jpeg'):
        if not header.startswith(b'\xff\xd8\xff'):
            return False, "Invalid JPEG image signature."
    else:
        return False, "Unsupported profile image format."

    return True, sec_name


def save_uploaded_file(file_storage, folder_prefix, filename):
    """Saves an uploaded file to private S3 when enabled/available, with safe local fallback."""
    try:
        use_s3 = bool(current_app.config.get('USE_S3', getattr(Config, 'USE_S3', False)))
        bucket = current_app.config.get('S3_BUCKET_NAME', getattr(Config, 'S3_BUCKET_NAME', None))
    except RuntimeError:
        use_s3 = getattr(Config, 'USE_S3', False)
        bucket = getattr(Config, 'S3_BUCKET_NAME', None)

    if use_s3 and bucket:
        try:
            s3 = get_s3_client()
            s3_key = f"{folder_prefix}/{os.path.basename(filename)}"
            content_type = file_storage.content_type or mimetypes.guess_type(filename)[0] or 'application/octet-stream'
            file_storage.seek(0)
            s3.upload_fileobj(
                file_storage,
                bucket,
                s3_key,
                ExtraArgs={'ContentType': content_type}
            )
            return s3_key
        except Exception as e:
            print(f"[Storage] Warning: S3 upload failed ({e}); falling back to local uploads directory.")

    dest_dir = _get_local_upload_dir(folder_prefix)
    local_path = safe_resolve_path(dest_dir, filename)
    file_storage.seek(0)
    file_storage.save(local_path)
    return local_path


def retrieve_file_stream(folder_prefix, filename):
    """Retrieves file stream and mime-type from S3 (production) or local disk (dev/fallback)."""
    clean_name = os.path.basename(filename or '')
    if not clean_name:
        raise FileNotFoundError("Missing filename.")
    try:
        use_s3 = bool(current_app.config.get('USE_S3', getattr(Config, 'USE_S3', False)))
        bucket = current_app.config.get('S3_BUCKET_NAME', getattr(Config, 'S3_BUCKET_NAME', None))
    except RuntimeError:
        use_s3 = getattr(Config, 'USE_S3', False)
        bucket = getattr(Config, 'S3_BUCKET_NAME', None)

    content_type, _ = mimetypes.guess_type(clean_name)
    content_type = content_type or 'application/octet-stream'

    if use_s3 and bucket:
        try:
            s3 = get_s3_client()
            s3_key = f"{folder_prefix}/{clean_name}"
            obj = s3.get_object(Bucket=bucket, Key=s3_key)
            data = obj['Body'].read()
            s3_content_type = obj.get('ContentType', content_type)
            return io.BytesIO(data), s3_content_type, clean_name
        except Exception as e:
            dest_dir = _get_local_upload_dir(folder_prefix)
            local_path = safe_resolve_path(dest_dir, clean_name)
            if os.path.exists(local_path):
                with open(local_path, 'rb') as f:
                    return io.BytesIO(f.read()), content_type, clean_name
            raise FileNotFoundError(f"File {clean_name} not found in S3 or local storage: {e}")

    dest_dir = _get_local_upload_dir(folder_prefix)
    local_path = safe_resolve_path(dest_dir, clean_name)
    if os.path.exists(local_path):
        with open(local_path, 'rb') as f:
            return io.BytesIO(f.read()), content_type, clean_name
    raise FileNotFoundError(f"File {clean_name} not found on local disk.")


def validate_password_policy(password: str):
    """Enforce strong password policy: >=8 chars, upper, lower, and digit."""
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r'[A-Z]', password):
        return False, "Password must contain at least one uppercase letter."
    if not re.search(r'[a-z]', password):
        return False, "Password must contain at least one lowercase letter."
    if not re.search(r'\d', password):
        return False, "Password must contain at least one number."
    return True, ""


def compute_letter_grade(percentage: float) -> str:
    """Convert numeric percentage into university letter grade."""
    if percentage >= 90:
        return "A+"
    if percentage >= 80:
        return "A"
    if percentage >= 70:
        return "B+"
    if percentage >= 60:
        return "B"
    if percentage >= 50:
        return "C"
    if percentage >= 40:
        return "D"
    return "F"


def is_safe_next_url(target: str) -> bool:
    """Prevent open redirect vulnerabilities on login redirects."""
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith('/')


def dashboard_url_for_role(role: str) -> str:
    if role == 'Admin':
        return url_for('admin_dashboard_page')
    if role == 'Faculty':
        return url_for('faculty_dashboard_page')
    return url_for('student_dashboard_page')


def reset_rate_limiter():
    """Helper used in tests to clear in-memory login throttling."""
    _LOGIN_FAILURES.clear()


def create_app(config_class=Config):
    """Application factory pattern to configure and initialize Flask."""
    app = Flask(__name__)
    app.config.from_object(config_class)
    app.config.setdefault('UPLOAD_ASSIGNMENTS_DIR', UPLOAD_ASSIGNMENTS_DIR)
    app.config.setdefault('UPLOAD_SUBMISSIONS_DIR', UPLOAD_SUBMISSIONS_DIR)
    app.config.setdefault('UPLOAD_PROFILES_DIR', UPLOAD_PROFILES_DIR)

    if getattr(config_class, 'IS_PRODUCTION', False) or app.config.get('IS_PRODUCTION', False):
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=1,
            x_prefix=1
        )

    db.init_app(app)

    if app.config.get('AUTO_INIT_DB'):
        _bootstrap_cloud_database_if_empty(app)

    # --------------------------------------------------------------------------
    # Security Helpers: CSRF, Session Validation, RBAC Decorators
    # --------------------------------------------------------------------------
    def get_csrf_token() -> str:
        if 'csrf_token' not in session:
            session['csrf_token'] = secrets.token_hex(32)
        return session['csrf_token']

    def wants_json_response() -> bool:
        if request.path.startswith('/api/') or request.is_json:
            return True
        best = request.accept_mimetypes.best_match(['application/json', 'text/html'])
        return best == 'application/json' and (
            request.accept_mimetypes[best] > request.accept_mimetypes['text/html']
        )

    def get_current_user():
        uid = session.get('user_id')
        if not uid:
            return None
        user = db.session.get(User, uid)
        if not user or not user.is_active:
            session.clear()
            return None
        return user

    @app.context_processor
    def inject_template_context():
        user = get_current_user()
        return {
            "csrf_token": get_csrf_token(),
            "current_user": user,
            "current_student": user.student_profile if (user and user.role == 'Student') else None,
            "current_faculty": user.faculty_profile if (user and user.role == 'Faculty') else None,
        }

    @app.before_request
    def enforce_security_checks():
        # 1. Verify active user session on every request
        if 'user_id' in session:
            user = db.session.get(User, session['user_id'])
            if not user or not user.is_active:
                session.clear()

        # 2. Enforce CSRF protection on all state-changing requests
        if app.config.get('ENABLE_CSRF', True) and request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            session_token = session.get('csrf_token')
            req_token = (
                request.headers.get('X-CSRF-Token')
                or request.form.get('csrf_token')
            )
            if not req_token and request.is_json:
                json_body = request.get_json(silent=True) or {}
                if isinstance(json_body, dict):
                    req_token = json_body.get('csrf_token')

            if not session_token or not req_token or not hmac.compare_digest(str(session_token), str(req_token)):
                msg = "CSRF token missing or invalid. Please refresh the page and try again."
                if wants_json_response():
                    return jsonify({"status": "error", "message": msg}), 403
                flash(msg, "danger")
                return redirect(request.referrer or url_for('login'))

    @app.after_request
    def prevent_stale_api_cache(response):
        """Ensure dynamic API rosters, marks, and dashboards are never cached by browsers or proxies."""
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
        return response

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_current_user()
            if not user:
                if wants_json_response():
                    return jsonify({"status": "error", "message": "Authentication required. Please log in."}), 401
                return redirect(url_for('login', next=request.path))
            return fn(*args, **kwargs)
        return wrapper

    def role_required(*roles):
        def decorator(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = get_current_user()
                if not user:
                    if wants_json_response():
                        return jsonify({"status": "error", "message": "Authentication required."}), 401
                    return redirect(url_for('login', next=request.path))
                if user.role not in roles:
                    if wants_json_response():
                        return jsonify({
                            "status": "error",
                            "message": f"Forbidden: Access restricted to {', '.join(roles)} role(s)."
                        }), 403
                    return render_template(
                        'error.html',
                        code=403,
                        title="Access Restricted",
                        message=f"Your account role ({user.role}) does not have permission to access this resource."
                    ), 403
                return fn(*args, **kwargs)
            return wrapper
        return decorator

    def _can_access_course(user: User, course: Course) -> bool:
        if user.role == 'Admin':
            return True
        if user.role == 'Faculty' and user.faculty_profile:
            return course.faculty_id == user.faculty_profile.faculty_id
        return False

    def _can_access_student_data(user: User, student_id: int) -> bool:
        if user.role == 'Admin':
            return True
        if user.role == 'Student' and user.student_profile:
            return user.student_profile.student_id == student_id
        return False

    # ==========================================================================
    # AUTHENTICATION & REGISTRATION ROUTES
    # ==========================================================================
    @app.route('/api/auth/csrf', methods=['GET'])
    def get_csrf_endpoint():
        """Returns a fresh CSRF token tied to the current session."""
        return jsonify({"status": "success", "csrf_token": get_csrf_token()}), 200

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        """University portal sign-in supporting HTML forms, AJAX, and JSON APIs."""
        if request.method in ('GET', 'HEAD'):
            user = get_current_user()
            if wants_json_response():
                if user:
                    return jsonify({
                        "status": "authenticated",
                        "csrf_token": get_csrf_token(),
                        "user": {
                            "user_id": user.user_id,
                            "name": user.name,
                            "email": user.email,
                            "role": user.role,
                            "student_id": user.student_profile.student_id if user.student_profile else None,
                            "faculty_id": user.faculty_profile.faculty_id if user.faculty_profile else None
                        }
                    }), 200
                return jsonify({
                    "status": "unauthenticated",
                    "csrf_token": get_csrf_token(),
                    "message": "Please submit POST credentials to log in."
                }), 200

            if user:
                return redirect(dashboard_url_for_role(user.role))
            return render_template('login.html', next_url=request.args.get('next', ''))

        # POST Login
        data = request.get_json(silent=True) if request.is_json else request.form
        data = data or {}
        email = (data.get('email') or '').strip().lower()
        password = data.get('password') or ''
        next_url = (data.get('next') or request.args.get('next') or '').strip()

        client_ip = request.remote_addr or 'unknown'
        rate_key = f"{client_ip}:{email or 'anon'}"
        now_ts = time.time()

        # Prune old failures and check rate limit
        failures = _LOGIN_FAILURES[rate_key]
        while failures and now_ts - failures[0] > RATE_LIMIT_WINDOW_SECONDS:
            failures.popleft()

        if len(failures) >= RATE_LIMIT_MAX_ATTEMPTS:
            err_msg = "Too many failed login attempts. Please wait 2 minutes before trying again."
            if wants_json_response():
                return jsonify({"status": "error", "message": err_msg}), 429
            flash(err_msg, "danger")
            return render_template('login.html', next_url=next_url, email_prefill=email), 429

        if not email or not password:
            err_msg = "University email and password are required."
            if wants_json_response():
                return jsonify({"status": "error", "message": err_msg}), 400
            flash(err_msg, "warning")
            return render_template('login.html', next_url=next_url, email_prefill=email), 400

        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            failures.append(now_ts)
            err_msg = "Invalid university email or password."
            if wants_json_response():
                return jsonify({"status": "error", "message": err_msg}), 401
            flash(err_msg, "danger")
            return render_template('login.html', next_url=next_url, email_prefill=email), 401

        if not user.is_active:
            err_msg = "This account has been deactivated. Please contact the university administrator."
            if wants_json_response():
                return jsonify({"status": "error", "message": err_msg}), 403
            flash(err_msg, "danger")
            return render_template('login.html', next_url=next_url, email_prefill=email), 403

        # Clear rate limiter on success & regenerate session (prevents session fixation)
        _LOGIN_FAILURES.pop(rate_key, None)
        session.clear()
        session.permanent = True
        session['user_id'] = user.user_id
        session['email'] = user.email
        session['name'] = user.name
        session['role'] = user.role
        session['csrf_token'] = secrets.token_hex(32)

        if user.role == 'Student' and user.student_profile:
            session['student_id'] = user.student_profile.student_id
        elif user.role == 'Faculty' and user.faculty_profile:
            session['faculty_id'] = user.faculty_profile.faculty_id

        target_redirect = next_url if is_safe_next_url(next_url) else dashboard_url_for_role(user.role)

        if wants_json_response():
            return jsonify({
                "status": "success",
                "message": f"Welcome, {user.name}!",
                "redirect_url": target_redirect,
                "csrf_token": session['csrf_token'],
                "user": {
                    "user_id": user.user_id,
                    "name": user.name,
                    "email": user.email,
                    "role": user.role,
                    "student_id": session.get('student_id'),
                    "faculty_id": session.get('faculty_id')
                }
            }), 200

        flash(f"Welcome back, {user.name}!", "success")
        return redirect(target_redirect)

    @app.route('/register', methods=['GET', 'POST'])
    def register():
        """
        Student self-registration page and handler.
        Always assigns User.role = 'Student' and prevents public Admin/Faculty creation.
        Creates User, Student, and selected Course Enrollment records atomically.
        """
        available_courses = Course.query.order_by(Course.course_code.asc()).all()

        if request.method in ('GET', 'HEAD'):
            user = get_current_user()
            if user:
                return redirect(dashboard_url_for_role(user.role))
            return render_template('register.html', courses=available_courses, form_data={})

        data = request.get_json(silent=True) if request.is_json else request.form
        data = data or {}

        name = (data.get('name') or '').strip()
        email = (data.get('email') or '').strip().lower()
        roll_number = (data.get('roll_number') or '').strip().upper()
        department = (data.get('department') or '').strip()
        program = (data.get('program') or data.get('course') or '').strip()
        year_raw = data.get('year_of_study', '1')
        section = (data.get('section') or '').strip().upper()
        password = data.get('password') or ''
        confirm_password = data.get('confirm_password') or ''

        if request.is_json:
            selected_course_ids = data.get('course_ids', [])
        else:
            selected_course_ids = request.form.getlist('course_ids')

        errors = []
        if not name or len(name) < 2:
            errors.append("Full name is required (at least 2 characters).")
        if not email or not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
            errors.append("A valid university email address is required.")
        if not roll_number or len(roll_number) < 3:
            errors.append("Student ID / Roll number is required.")
        if not department:
            errors.append("Department is required.")
        if not program:
            errors.append("Academic program is required.")
        if not section or len(section) > 10:
            errors.append("Valid section (e.g., A, B, C) is required.")

        try:
            year_of_study = int(year_raw)
            if year_of_study < 1 or year_of_study > 6:
                errors.append("Year of study must be between 1 and 6.")
        except (TypeError, ValueError):
            errors.append("Year of study must be a valid number.")
            year_of_study = 1

        if password != confirm_password:
            errors.append("Password and confirm password do not match.")

        ok_pwd, pwd_msg = validate_password_policy(password)
        if not ok_pwd:
            errors.append(pwd_msg)

        # Uniqueness checks
        if email and User.query.filter_by(email=email).first():
            errors.append("An account with this university email already exists.")
        if roll_number and Student.query.filter_by(roll_number=roll_number).first():
            errors.append("A student with this roll number is already registered.")

        # Validate selected course IDs
        valid_courses = []
        seen_cids = set()
        for cid_raw in selected_course_ids:
            try:
                cid = int(cid_raw)
            except (TypeError, ValueError):
                continue
            if cid in seen_cids:
                continue
            course_obj = db.session.get(Course, cid)
            if not course_obj:
                errors.append(f"Selected course ID {cid} does not exist.")
            else:
                valid_courses.append(course_obj)
                seen_cids.add(cid)

        if errors:
            if wants_json_response():
                return jsonify({"status": "error", "message": errors[0], "errors": errors}), 400
            for e in errors:
                flash(e, "danger")
            return render_template('register.html', courses=available_courses, form_data=data), 400

        if not wants_json_response() and not valid_courses and available_courses:
            flash("Please select at least one course so your account is automatically linked with its assigned faculty.", "danger")
            return render_template('register.html', courses=available_courses, form_data=data), 400

        # Atomic transaction for User + Student + Enrollments
        try:
            new_user = User(
                name=name,
                email=email,
                role='Student',  # Strictly hardcoded to Student
                is_active=True
            )
            new_user.set_password(password)
            db.session.add(new_user)
            db.session.flush()

            new_student = Student(
                user_id=new_user.user_id,
                roll_number=roll_number,
                section=section,
                course=program,
                department=department,
                year_of_study=year_of_study
            )
            db.session.add(new_student)
            db.session.flush()

            for c in valid_courses:
                db.session.add(Enrollment(student_id=new_student.student_id, course_id=c.course_id))

            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            msg = "Duplicate email or roll number detected. Registration aborted."
            if wants_json_response():
                return jsonify({"status": "error", "message": msg}), 409
            flash(msg, "danger")
            return render_template('register.html', courses=available_courses, form_data=data), 409
        except Exception as e:
            db.session.rollback()
            if wants_json_response():
                return jsonify({"status": "error", "message": str(e)}), 500
            flash(f"Registration failed: {e}", "danger")
            return render_template('register.html', courses=available_courses, form_data=data), 500

        # Log the new student in immediately with fresh session (anti-fixation)
        session.clear()
        session.permanent = True
        session['user_id'] = new_user.user_id
        session['email'] = new_user.email
        session['name'] = new_user.name
        session['role'] = 'Student'
        session['student_id'] = new_student.student_id
        session['csrf_token'] = secrets.token_hex(32)

        matched_faculty_summary = [
            f"{c.course_code} ({c.assigned_faculty.user.name})"
            if (c.assigned_faculty and c.assigned_faculty.user)
            else f"{c.course_code} (Faculty assignment pending)"
            for c in valid_courses
        ]

        if wants_json_response():
            return jsonify({
                "status": "success",
                "message": "Student registration complete!",
                "redirect_url": url_for('student_dashboard_page'),
                "csrf_token": session['csrf_token'],
                "student": {
                    "student_id": new_student.student_id,
                    "user_id": new_user.user_id,
                    "name": new_user.name,
                    "email": new_user.email,
                    "roll_number": new_student.roll_number,
                    "department": new_student.department,
                    "program": new_student.course,
                    "year_of_study": new_student.year_of_study,
                    "section": new_student.section,
                    "enrolled_courses": [c.course_code for c in valid_courses],
                    "matched_faculty": matched_faculty_summary
                }
            }), 201

        if matched_faculty_summary:
            flash(f"Registration successful! Enrolled & matched with faculty: {', '.join(matched_faculty_summary)}.", "success")
        else:
            flash("Registration successful! Your student portal is ready.", "success")
        return redirect(url_for('student_dashboard_page'))

    @app.route('/logout', methods=['GET', 'POST'])
    def logout():
        """Logs out the user, clears the session, and redirects or returns JSON."""
        session.clear()
        session['csrf_token'] = secrets.token_hex(32)
        if wants_json_response():
            return jsonify({"status": "success", "message": "Logged out successfully."}), 200
        flash("You have been signed out safely.", "info")
        return redirect(url_for('login'))

    @app.route('/api/auth/status', methods=['GET'])
    def auth_status():
        """Returns the current user authentication status from session."""
        user = get_current_user()
        if user:
            return jsonify({
                "status": "authenticated",
                "csrf_token": get_csrf_token(),
                "user": {
                    "user_id": user.user_id,
                    "name": user.name,
                    "email": user.email,
                    "role": user.role,
                    "student_id": user.student_profile.student_id if user.student_profile else None,
                    "faculty_id": user.faculty_profile.faculty_id if user.faculty_profile else None
                }
            }), 200
        return jsonify({"status": "unauthenticated", "csrf_token": get_csrf_token(), "user": None}), 200

    @app.route('/api/debug/headers', methods=['GET'])
    @role_required('Admin')
    def debug_headers():
        """Diagnostic route restricted to Admin in non-production environments."""
        if app.config.get('IS_PRODUCTION'):
            return jsonify({"status": "error", "message": "Not found"}), 404
        return jsonify({
            "is_secure": request.is_secure,
            "scheme": request.scheme,
            "host": request.host,
            "url": request.url,
            "url_for_index": url_for('index', _external=True),
            "remote_addr": request.remote_addr,
            "forwarded_for": request.headers.get('X-Forwarded-For'),
            "forwarded_proto": request.headers.get('X-Forwarded-Proto'),
            "cf_connecting_ip": request.headers.get('CF-Connecting-IP'),
            "cf_visitor": request.headers.get('CF-Visitor')
        }), 200

    # ==========================================================================
    # PUBLIC CATALOG & LANDING ROUTES
    # ==========================================================================
    @app.route('/api/courses/public', methods=['GET'])
    def get_public_courses():
        """Lists available courses and assigned faculty names for registration."""
        courses = Course.query.order_by(Course.course_code.asc()).all()
        result = []
        for c in courses:
            fac = c.assigned_faculty
            fac_name = fac.user.name if (fac and fac.user) else "Faculty assignment pending"
            result.append({
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "faculty_assigned": bool(fac and fac.user),
                "faculty_name": fac_name,
                "faculty_department": fac.department if fac else ""
            })
        return jsonify({"status": "success", "courses": result}), 200

    @app.route('/', methods=['GET'])
    def index():
        """Public University Academic Portal Landing Page."""
        courses = Course.query.order_by(Course.course_code.asc()).all()
        stats = {
            "students": Student.query.count(),
            "faculty": Faculty.query.count(),
            "courses": len(courses),
            "assignments": Assignment.query.count()
        }
        return render_template('index.html', courses=courses, stats=stats)

    # ==========================================================================
    # PROFILE MANAGEMENT & AVATAR STORAGE
    # ==========================================================================
    @app.route('/uploads/profiles/<path:filename>', methods=['GET'])
    @login_required
    def serve_profile_picture(filename):
        """Serves profile pictures safely to authenticated users."""
        if '..' in filename or '/' in filename or '\\' in filename:
            abort(400)
        safe_name = os.path.basename(filename)
        try:
            stream, mime, dl_name = retrieve_file_stream('profiles', safe_name)
            return send_file(stream, mimetype=mime, as_attachment=False, download_name=dl_name)
        except (FileNotFoundError, ValueError):
            abort(404)

    @app.route('/profile', methods=['GET', 'POST'])
    @app.route('/student/profile', methods=['GET', 'POST'])
    @app.route('/faculty/profile', methods=['GET', 'POST'])
    @login_required
    def profile_page():
        """Personal profile page for Student, Faculty, and Admin users."""
        user = get_current_user()
        if request.path == '/student/profile' and user.role not in ('Student', 'Admin'):
            return render_template('error.html', code=403, title="Access Restricted", message="Student profile view is restricted."), 403
        if request.path == '/faculty/profile' and user.role not in ('Faculty', 'Admin'):
            return render_template('error.html', code=403, title="Access Restricted", message="Faculty profile view is restricted."), 403
        student = user.student_profile if user.role == 'Student' else None
        faculty = user.faculty_profile if user.role == 'Faculty' else None

        if request.method == 'POST':
            action = request.form.get('action', 'update_profile')

            if action == 'change_password':
                current_pwd = request.form.get('current_password', '')
                new_pwd = request.form.get('new_password', '')
                confirm_pwd = request.form.get('confirm_password', '')

                if not user.check_password(current_pwd):
                    flash("Current password is incorrect.", "danger")
                    return redirect(url_for('profile_page'))
                if new_pwd != confirm_pwd:
                    flash("New password and confirmation do not match.", "danger")
                    return redirect(url_for('profile_page'))
                ok_pwd, pwd_msg = validate_password_policy(new_pwd)
                if not ok_pwd:
                    flash(pwd_msg, "danger")
                    return redirect(url_for('profile_page'))

                user.set_password(new_pwd)
                db.session.commit()
                flash("Password updated successfully.", "success")
                return redirect(url_for('profile_page'))

            # Update permitted profile info
            new_name = (request.form.get('name') or '').strip()
            if not new_name or len(new_name) < 2:
                flash("Name must be at least 2 characters long.", "danger")
                return redirect(url_for('profile_page'))

            user.name = new_name
            session['name'] = new_name

            if student:
                new_sec = (request.form.get('section') or student.section).strip().upper()
                new_dept = (request.form.get('department') or student.department).strip()
                if new_sec and len(new_sec) <= 10:
                    student.section = new_sec
                if new_dept:
                    student.department = new_dept

            if faculty:
                new_dept = (request.form.get('department') or faculty.department).strip()
                if new_dept:
                    faculty.department = new_dept

            # Optional profile picture upload (2 MB limit + magic-byte validation)
            if 'profile_picture' in request.files:
                pic = request.files['profile_picture']
                if pic and pic.filename:
                    ok_img, img_res = validate_profile_image(pic)
                    if not ok_img:
                        flash(img_res, "danger")
                        return redirect(url_for('profile_page'))
                    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
                    saved_name = f"avatar_u{user.user_id}_{ts}_{img_res}"
                    save_uploaded_file(pic, 'profiles', saved_name)
                    user.profile_picture = saved_name
                    if student:
                        student.profile_picture = saved_name

            db.session.commit()
            flash("Profile details updated successfully.", "success")
            return redirect(url_for('profile_page'))

        enrolled_faculty_matches = student.get_assigned_faculty() if student else []
        assigned_courses = faculty.get_assigned_courses() if faculty else []

        return render_template(
            'profile.html',
            user=user,
            student=student,
            faculty=faculty,
            enrolled_faculty_matches=enrolled_faculty_matches,
            assigned_courses=assigned_courses
        )

    # ==========================================================================
    # ROLE-BASED WEB PORTAL PAGES
    # ==========================================================================
    @app.route('/student/dashboard', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_dashboard_page():
        """Personalized student overview dashboard."""
        user = get_current_user()
        student = user.student_profile
        if not student and user.role == 'Admin':
            student = Student.query.first()
        return render_template('student_dashboard.html', target_student=student)

    @app.route('/student/attendance', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_attendance_page():
        return render_template('student_attendance.html')

    @app.route('/student/marks', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_marks_page():
        return render_template('student_marks.html')

    @app.route('/student/assignments', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_assignments_page():
        return render_template('student_assignments.html')

    @app.route('/student/timetable', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_timetable_page():
        """Personalized weekly timetable generated from the student's enrolled courses."""
        return render_template('student_timetable.html')

    @app.route('/faculty/dashboard', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def faculty_dashboard_page():
        """Faculty portal overview with assigned courses and enrolled students."""
        return render_template('faculty_dashboard.html')

    @app.route('/faculty/attendance', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def faculty_attendance_page():
        return render_template('faculty_attendance.html')

    @app.route('/faculty/marks', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def faculty_marks_page():
        return render_template('faculty_marks.html')

    @app.route('/faculty/assignments', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def faculty_assignments_page():
        return render_template('faculty_assignments.html')

    @app.route('/admin/dashboard', methods=['GET'])
    @role_required('Admin')
    def admin_dashboard_page():
        """System administration console."""
        return render_template('admin_dashboard.html')

    # ==========================================================================
    # STUDENT DASHBOARD, TIMETABLE & SELF-ENROLLMENT APIs
    # ==========================================================================
    TIMETABLE_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    TIMETABLE_SLOTS = [
        {"index": 0, "label": "09:00 – 09:50", "short": "09:00"},
        {"index": 1, "label": "10:00 – 10:50", "short": "10:00"},
        {"index": 2, "label": "11:10 – 12:00", "short": "11:10"},
        {"index": 3, "label": "01:30 – 02:20", "short": "01:30"},
        {"index": 4, "label": "02:30 – 03:20", "short": "02:30"},
    ]
    PRESET_COURSE_SLOTS = {
        'CS401': [
            (0, 0, 'C-201', 'Lecture'),
            (2, 1, 'C-201', 'Lecture'),
            (4, 2, 'Cloud Lab 1', 'Lab'),
        ],
        'CS302': [
            (0, 1, 'C-204', 'Lecture'),
            (1, 2, 'C-204', 'Lecture'),
            (3, 0, 'DB Lab 2', 'Lab'),
        ],
        'IT305': [
            (1, 0, 'IT-105', 'Lecture'),
            (3, 1, 'IT-105', 'Lecture'),
            (4, 3, 'Net Lab 1', 'Lab'),
        ],
        'CS304': [
            (1, 1, 'C-202', 'Lecture'),
            (2, 3, 'C-202', 'Lecture'),
            (3, 4, 'OS Lab 1', 'Lab'),
        ],
        'IT402': [
            (0, 3, 'IT-108', 'Lecture'),
            (2, 0, 'IT-108', 'Lecture'),
            (4, 0, 'Web Lab 1', 'Lab'),
        ],
    }
    TIMETABLE_COLORS = ['lavender', 'mint', 'sky', 'peach', 'amber', 'teal']

    def _build_student_timetable(enrolled_courses):
        """Deterministically builds a clash-free Mon-Fri weekly timetable from enrolled courses."""
        occupied = set()
        entries = []
        color_map = {}

        # First place preset courses so core schedules remain stable across cohorts
        sorted_courses = sorted(enrolled_courses, key=lambda c: c.course_code)
        for idx, c in enumerate(sorted_courses):
            code = (c.course_code or '').upper()
            color_map[code] = TIMETABLE_COLORS[idx % len(TIMETABLE_COLORS)]
            fac = c.assigned_faculty
            fac_name = fac.user.name if fac and fac.user else 'Faculty assignment pending'
            fac_email = fac.user.email if fac and fac.user else ''

            if code in PRESET_COURSE_SLOTS:
                for day_idx, slot_idx, room, kind in PRESET_COURSE_SLOTS[code]:
                    occupied.add((day_idx, slot_idx))
                    entries.append({
                        "day": TIMETABLE_DAYS[day_idx],
                        "day_index": day_idx,
                        "slot_index": slot_idx,
                        "time": TIMETABLE_SLOTS[slot_idx]["label"],
                        "course_id": c.course_id,
                        "course_code": c.course_code,
                        "course_name": c.course_name,
                        "faculty_name": fac_name,
                        "faculty_email": fac_email,
                        "room": room,
                        "type": kind,
                        "color": color_map[code],
                    })

        # Place any custom/admin-created courses into remaining free clash-free slots
        free_slots = [
            (d, s)
            for s in range(len(TIMETABLE_SLOTS))
            for d in range(len(TIMETABLE_DAYS))
            if (d, s) not in occupied
        ]
        for idx, c in enumerate(sorted_courses):
            code = (c.course_code or '').upper()
            if code in PRESET_COURSE_SLOTS:
                continue
            fac = c.assigned_faculty
            fac_name = fac.user.name if fac and fac.user else 'Faculty assignment pending'
            fac_email = fac.user.email if fac and fac.user else ''
            picked = []
            for _ in range(3):
                if not free_slots:
                    break
                # Prefer spreading across distinct days
                candidate = next(
                    (pair for pair in free_slots if pair[0] not in {p[0] for p in picked}),
                    free_slots[0]
                )
                free_slots.remove(candidate)
                picked.append(candidate)
            for j, (day_idx, slot_idx) in enumerate(picked):
                kind = 'Lab' if j == 2 else 'Lecture'
                room = f"Lab-{(c.course_id % 4) + 1}" if kind == 'Lab' else f"R-30{(c.course_id % 9) + 1}"
                entries.append({
                    "day": TIMETABLE_DAYS[day_idx],
                    "day_index": day_idx,
                    "slot_index": slot_idx,
                    "time": TIMETABLE_SLOTS[slot_idx]["label"],
                    "course_id": c.course_id,
                    "course_code": c.course_code,
                    "course_name": c.course_name,
                    "faculty_name": fac_name,
                    "faculty_email": fac_email,
                    "room": room,
                    "type": kind,
                    "color": color_map[code],
                })

        entries.sort(key=lambda e: (e["day_index"], e["slot_index"]))
        return entries

    @app.route('/api/student/timetable', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_timetable_data():
        """Returns the authenticated student's personalized weekly timetable based on enrollments."""
        user = get_current_user()
        if user.role == 'Student':
            student = user.student_profile
        else:
            req_sid = request.args.get('student_id', type=int)
            student = db.session.get(Student, req_sid) if req_sid else Student.query.first()

        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404

        enrollments = Enrollment.query.filter_by(student_id=student.student_id).all()
        enrolled_courses = [e.course for e in enrollments if e.course]
        entries = _build_student_timetable(enrolled_courses)

        return jsonify({
            "status": "success",
            "student": {
                "student_id": student.student_id,
                "name": student.user.name if student.user else user.name,
                "roll_number": student.roll_number,
                "section": student.section,
                "department": student.department,
                "program": student.course,
            },
            "days": TIMETABLE_DAYS,
            "slots": TIMETABLE_SLOTS,
            "total_courses": len(enrolled_courses),
            "total_classes_per_week": len(entries),
            "entries": entries,
        })

    # ==========================================================================
    # EXTENDED ERP FEATURES: FACULTY TIMETABLE, GRADE CARD, NOTICES,
    # LEAVE REQUESTS, SUBMISSION FEEDBACK, CSV EXPORTS, QR ATTENDANCE, CALENDAR
    # ==========================================================================
    @app.route('/faculty/timetable', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def faculty_timetable_page():
        return render_template('faculty_timetable.html')

    @app.route('/api/faculty/timetable', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_faculty_timetable_data():
        user = get_current_user()
        if user.role == 'Faculty':
            fac = user.faculty_profile
        else:
            req_fid = request.args.get('faculty_id', type=int)
            fac = db.session.get(Faculty, req_fid) if req_fid else Faculty.query.first()
        if not fac:
            return jsonify({"status": "error", "message": "Faculty profile not found."}), 404
        courses = Course.query.filter_by(faculty_id=fac.faculty_id).order_by(Course.course_code).all()
        entries = _build_student_timetable(courses)
        return jsonify({
            "status": "success",
            "faculty": {
                "faculty_id": fac.faculty_id,
                "name": fac.user.name if fac.user else user.name,
                "department": fac.department,
                "email": fac.user.email if fac.user else user.email,
            },
            "days": TIMETABLE_DAYS,
            "slots": TIMETABLE_SLOTS,
            "total_courses": len(courses),
            "total_classes_per_week": len(entries),
            "entries": entries,
        })

    def _grade_point_from_pct(pct):
        if pct >= 90:
            return 'O', 10.0
        if pct >= 80:
            return 'A+', 9.0
        if pct >= 70:
            return 'A', 8.0
        if pct >= 60:
            return 'B+', 7.0
        if pct >= 50:
            return 'B', 6.0
        if pct >= 40:
            return 'C', 5.0
        return 'F', 0.0

    @app.route('/student/gradecard', methods=['GET'])
    @role_required('Student', 'Admin')
    def student_gradecard_page():
        return render_template('student_gradecard.html')

    @app.route('/api/student/gradecard', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_gradecard_data():
        user = get_current_user()
        if user.role == 'Student':
            student = user.student_profile
        else:
            req_sid = request.args.get('student_id', type=int)
            student = db.session.get(Student, req_sid) if req_sid else Student.query.first()
        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404

        enrollments = Enrollment.query.filter_by(student_id=student.student_id).all()
        course_rows = []
        total_credits = 0
        weighted_points = 0.0

        for enr in enrollments:
            c = enr.course
            if not c:
                continue
            credits = 4 if (c.course_code or '').upper().startswith('CS4') or (c.course_code or '').upper().startswith('IT4') else 3
            assessments = Assessment.query.filter_by(course_id=c.course_id).all()
            obtained_total = 0.0
            max_total = 0.0
            for a in assessments:
                mk = Mark.query.filter_by(assessment_id=a.assessment_id, student_id=student.student_id).first()
                if mk:
                    obtained_total += float(mk.obtained_marks)
                    max_total += float(a.maximum_marks)
            pct = round((obtained_total / max_total) * 100, 2) if max_total > 0 else None
            if pct is not None:
                letter, gp = _grade_point_from_pct(pct)
                total_credits += credits
                weighted_points += gp * credits
            else:
                letter, gp = 'Pending', None
            course_rows.append({
                "course_code": c.course_code,
                "course_name": c.course_name,
                "credits": credits,
                "obtained": round(obtained_total, 2),
                "maximum": round(max_total, 2),
                "percentage": pct,
                "grade": letter,
                "grade_point": gp,
                "faculty_name": c.assigned_faculty.user.name if c.assigned_faculty and c.assigned_faculty.user else 'Pending',
            })

        cgpa = round(weighted_points / total_credits, 2) if total_credits > 0 else 0.0
        return jsonify({
            "status": "success",
            "student": {
                "student_id": student.student_id,
                "name": student.user.name if student.user else user.name,
                "roll_number": student.roll_number,
                "department": student.department,
                "program": student.course,
                "year_of_study": student.year_of_study,
                "section": student.section,
            },
            "sgpa": cgpa,
            "cgpa": cgpa,
            "total_credits_graded": total_credits,
            "courses": sorted(course_rows, key=lambda r: r['course_code']),
        })

    @app.route('/announcements', methods=['GET'])
    @login_required
    def announcements_page():
        return render_template('announcements.html')

    @app.route('/api/announcements', methods=['GET'])
    @login_required
    def list_announcements():
        user = get_current_user()
        query = Announcement.query
        if user.role == 'Student' and user.student_profile:
            cids = [e.course_id for e in Enrollment.query.filter_by(student_id=user.student_profile.student_id).all()]
            if cids:
                query = query.filter((Announcement.course_id.is_(None)) | (Announcement.course_id.in_(cids)))
            else:
                query = query.filter(Announcement.course_id.is_(None))
        elif user.role == 'Faculty' and user.faculty_profile:
            cids = [c.course_id for c in Course.query.filter_by(faculty_id=user.faculty_profile.faculty_id).all()]
            if cids:
                query = query.filter((Announcement.course_id.is_(None)) | (Announcement.course_id.in_(cids)))
            else:
                query = query.filter(Announcement.course_id.is_(None))

        items = query.order_by(Announcement.created_at.desc()).limit(50).all()
        if user.role == 'Admin':
            available_courses = Course.query.order_by(Course.course_code).all()
        elif user.role == 'Faculty' and user.faculty_profile:
            available_courses = Course.query.filter_by(faculty_id=user.faculty_profile.faculty_id).order_by(Course.course_code).all()
        else:
            available_courses = []

        return jsonify({
            "status": "success",
            "announcements": [
                {
                    "announcement_id": a.announcement_id,
                    "title": a.title,
                    "body": a.body,
                    "category": a.category,
                    "course_id": a.course_id,
                    "course_code": a.course.course_code if a.course else "ALL",
                    "posted_by": a.posted_by.name if a.posted_by else "University",
                    "posted_by_role": a.posted_by.role if a.posted_by else "",
                    "can_delete": user.role == 'Admin' or a.posted_by_user_id == user.user_id,
                    "created_at": a.created_at.strftime('%d %b %Y, %I:%M %p') if a.created_at else '',
                }
                for a in items
            ],
            "available_courses": [
                {"course_id": c.course_id, "course_code": c.course_code, "course_name": c.course_name}
                for c in available_courses
            ],
        })

    @app.route('/api/announcements', methods=['POST'])
    @role_required('Admin', 'Faculty')
    def create_announcement():
        user = get_current_user()
        data = request.get_json(silent=True) or request.form or {}
        title = (data.get('title') or '').strip()
        body = (data.get('body') or '').strip()
        category = (data.get('category') or 'Notice').strip()
        if category not in ('Notice', 'Exam', 'Holiday', 'Urgent'):
            category = 'Notice'
        course_id_raw = data.get('course_id')
        course_id = int(course_id_raw) if str(course_id_raw or '').strip().isdigit() else None

        if not title or not body:
            return jsonify({"status": "error", "message": "Title and message are required."}), 400
        if course_id is not None:
            course_obj = db.session.get(Course, course_id)
            if not course_obj:
                return jsonify({"status": "error", "message": "Course not found."}), 404
            if user.role == 'Faculty' and (not user.faculty_profile or course_obj.faculty_id != user.faculty_profile.faculty_id):
                return jsonify({"status": "error", "message": "You can only post notices for your assigned courses."}), 403
        elif user.role == 'Faculty':
            # Faculty notices must target a course they teach unless Admin
            assigned = Course.query.filter_by(faculty_id=user.faculty_profile.faculty_id).first() if user.faculty_profile else None
            if assigned:
                course_id = assigned.course_id

        ann = Announcement(
            title=title[:150],
            body=body,
            category=category,
            course_id=course_id,
            posted_by_user_id=user.user_id,
        )
        db.session.add(ann)
        db.session.commit()
        return jsonify({"status": "success", "announcement_id": ann.announcement_id, "message": "Announcement published."}), 201

    @app.route('/api/announcements/<int:announcement_id>', methods=['DELETE'])
    @role_required('Admin', 'Faculty')
    def delete_announcement(announcement_id):
        user = get_current_user()
        ann = db.session.get(Announcement, announcement_id)
        if not ann:
            return jsonify({"status": "error", "message": "Announcement not found."}), 404
        if user.role != 'Admin' and ann.posted_by_user_id != user.user_id:
            return jsonify({"status": "error", "message": "You can only delete your own announcements."}), 403
        db.session.delete(ann)
        db.session.commit()
        return jsonify({"status": "success", "message": "Announcement removed."})

    # --- Assignment Submission Grading & Feedback ---
    @app.route('/api/submissions/<int:submission_id>/feedback', methods=['GET', 'POST'])
    @login_required
    def submission_feedback_endpoint(submission_id):
        user = get_current_user()
        sub = db.session.get(Submission, submission_id)
        if not sub:
            return jsonify({"status": "error", "message": "Submission not found."}), 404
        assignment = sub.assignment
        course = assignment.course if assignment else None

        if request.method == 'GET':
            if user.role == 'Student' and (not user.student_profile or sub.student_id != user.student_profile.student_id):
                return jsonify({"status": "error", "message": "Forbidden"}), 403
            if user.role == 'Faculty' and (not user.faculty_profile or not course or course.faculty_id != user.faculty_profile.faculty_id):
                return jsonify({"status": "error", "message": "Forbidden"}), 403
            fb = SubmissionFeedback.query.filter_by(submission_id=submission_id).first()
            return jsonify({
                "status": "success",
                "feedback": None if not fb else {
                    "score": float(fb.score) if fb.score is not None else None,
                    "max_score": float(fb.max_score),
                    "feedback_text": fb.feedback_text or '',
                    "graded_by": fb.graded_by.name if fb.graded_by else '',
                    "graded_at": fb.graded_at.strftime('%d %b %Y, %I:%M %p') if fb.graded_at else '',
                }
            })

        # POST: Faculty or Admin only
        if user.role not in ('Faculty', 'Admin'):
            return jsonify({"status": "error", "message": "Only faculty or admin can grade submissions."}), 403
        if user.role == 'Faculty' and (not user.faculty_profile or not course or course.faculty_id != user.faculty_profile.faculty_id):
            return jsonify({"status": "error", "message": "You can only grade submissions for your assigned courses."}), 403

        data = request.get_json(silent=True) or request.form or {}
        feedback_text = (data.get('feedback_text') or '').strip()
        try:
            max_score = float(data.get('max_score', 100))
            score_raw = data.get('score')
            score = float(score_raw) if score_raw not in (None, '') else None
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Score and max score must be numeric."}), 400
        if max_score <= 0 or (score is not None and (score < 0 or score > max_score)):
            return jsonify({"status": "error", "message": f"Score must be between 0 and {max_score}."}), 400

        fb = SubmissionFeedback.query.filter_by(submission_id=submission_id).first()
        if not fb:
            fb = SubmissionFeedback(submission_id=submission_id)
            db.session.add(fb)
        fb.score = score
        fb.max_score = max_score
        fb.feedback_text = feedback_text
        fb.graded_by_user_id = user.user_id
        fb.graded_at = datetime.utcnow()
        sub.status = 'Graded'
        db.session.commit()
        return jsonify({"status": "success", "message": "Submission graded and feedback saved."})

    # --- Leave / Medical Excuse Requests ---
    @app.route('/leave-requests', methods=['GET'])
    @login_required
    def leave_requests_page():
        return render_template('leave_requests.html')

    @app.route('/api/leave-requests', methods=['GET'])
    @login_required
    def list_leave_requests():
        user = get_current_user()
        if user.role == 'Student' and user.student_profile:
            reqs = LeaveRequest.query.filter_by(student_id=user.student_profile.student_id).order_by(LeaveRequest.created_at.desc()).all()
            courses = [e.course for e in Enrollment.query.filter_by(student_id=user.student_profile.student_id).all() if e.course]
        elif user.role == 'Faculty' and user.faculty_profile:
            cids = [c.course_id for c in Course.query.filter_by(faculty_id=user.faculty_profile.faculty_id).all()]
            reqs = LeaveRequest.query.filter(LeaveRequest.course_id.in_(cids)).order_by(LeaveRequest.created_at.desc()).all() if cids else []
            courses = []
        else:
            reqs = LeaveRequest.query.order_by(LeaveRequest.created_at.desc()).all()
            courses = Course.query.order_by(Course.course_code).all()

        return jsonify({
            "status": "success",
            "requests": [
                {
                    "request_id": r.request_id,
                    "student_name": r.student.user.name if r.student and r.student.user else 'Student',
                    "roll_number": r.student.roll_number if r.student else '',
                    "course_code": r.course.course_code if r.course else '',
                    "course_name": r.course.course_name if r.course else '',
                    "leave_date": r.leave_date.isoformat() if r.leave_date else '',
                    "reason": r.reason,
                    "status": r.status,
                    "review_note": r.review_note or '',
                    "reviewed_by": r.reviewed_by.name if r.reviewed_by else '',
                }
                for r in reqs
            ],
            "available_courses": [
                {"course_id": c.course_id, "course_code": c.course_code, "course_name": c.course_name}
                for c in courses
            ],
        })

    @app.route('/api/leave-requests', methods=['POST'])
    @role_required('Student')
    def submit_leave_request():
        user = get_current_user()
        student = user.student_profile
        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404
        data = request.get_json(silent=True) or request.form or {}
        try:
            course_id = int(data.get('course_id', 0))
            leave_date = date.fromisoformat((data.get('leave_date') or '').strip())
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Valid course and leave date (YYYY-MM-DD) are required."}), 400
        reason = (data.get('reason') or '').strip()
        if not reason:
            return jsonify({"status": "error", "message": "Please provide a reason for your leave request."}), 400
        if not Enrollment.query.filter_by(student_id=student.student_id, course_id=course_id).first():
            return jsonify({"status": "error", "message": "You are not enrolled in this course."}), 403

        lr = LeaveRequest(student_id=student.student_id, course_id=course_id, leave_date=leave_date, reason=reason, status='Pending')
        db.session.add(lr)
        db.session.commit()
        return jsonify({"status": "success", "request_id": lr.request_id, "message": "Leave request submitted."}), 201

    @app.route('/api/leave-requests/<int:request_id>/review', methods=['POST'])
    @role_required('Faculty', 'Admin')
    def review_leave_request(request_id):
        user = get_current_user()
        lr = db.session.get(LeaveRequest, request_id)
        if not lr:
            return jsonify({"status": "error", "message": "Leave request not found."}), 404
        if user.role == 'Faculty' and (not user.faculty_profile or not lr.course or lr.course.faculty_id != user.faculty_profile.faculty_id):
            return jsonify({"status": "error", "message": "You can only review leave requests for your assigned courses."}), 403
        data = request.get_json(silent=True) or request.form or {}
        decision = (data.get('decision') or '').strip().capitalize()
        if decision not in ('Approved', 'Rejected'):
            return jsonify({"status": "error", "message": "Decision must be Approved or Rejected."}), 400
        lr.status = decision
        lr.review_note = (data.get('review_note') or '').strip()[:255]
        lr.reviewed_by_user_id = user.user_id

        # Automatically mark AttendanceRecord as 'Excused' on approval
        if decision == 'Approved':
            att_session = AttendanceSession.query.filter_by(course_id=lr.course_id, attendance_date=lr.leave_date).first()
            if not att_session:
                att_session = AttendanceSession(course_id=lr.course_id, attendance_date=lr.leave_date)
                db.session.add(att_session)
                db.session.flush()
            rec = AttendanceRecord.query.filter_by(session_id=att_session.session_id, student_id=lr.student_id).first()
            if rec:
                rec.attendance_status = 'Excused'
            else:
                db.session.add(AttendanceRecord(session_id=att_session.session_id, student_id=lr.student_id, attendance_status='Excused'))

        db.session.commit()
        return jsonify({"status": "success", "message": f"Leave request {decision.lower()}."})

    # --- CSV Exports (Faculty & Admin) ---
    @app.route('/api/export/students.csv', methods=['GET'])
    @role_required('Admin')
    def export_students_csv():
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['Roll Number', 'Name', 'Email', 'Department', 'Program', 'Year', 'Section', 'Status'])
        for st in Student.query.all():
            u = st.user
            writer.writerow([st.roll_number, u.name if u else '', u.email if u else '', st.department, st.course, st.year_of_study, st.section, 'Active' if u and u.is_active else 'Inactive'])
        return Response(out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=students_roster.csv'})

    @app.route('/api/export/attendance/<int:course_id>.csv', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def export_attendance_csv(course_id):
        user = get_current_user()
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found."}), 404
        if user.role == 'Faculty' and (not user.faculty_profile or course.faculty_id != user.faculty_profile.faculty_id):
            return jsonify({"status": "error", "message": "Forbidden"}), 403
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['Course Code', 'Date', 'Roll Number', 'Student Name', 'Status'])
        sessions = AttendanceSession.query.filter_by(course_id=course_id).order_by(AttendanceSession.attendance_date).all()
        for sess in sessions:
            for rec in sess.attendance_records:
                st = rec.student
                writer.writerow([course.course_code, sess.attendance_date.isoformat(), st.roll_number if st else '', st.user.name if st and st.user else '', rec.attendance_status])
        return Response(out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': f'attachment; filename={course.course_code}_attendance.csv'})

    @app.route('/api/export/marks/<int:course_id>.csv', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def export_marks_csv(course_id):
        user = get_current_user()
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found."}), 404
        if user.role == 'Faculty' and (not user.faculty_profile or course.faculty_id != user.faculty_profile.faculty_id):
            return jsonify({"status": "error", "message": "Forbidden"}), 403
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(['Course Code', 'Assessment', 'Roll Number', 'Student Name', 'Obtained', 'Maximum'])
        for a in Assessment.query.filter_by(course_id=course_id).all():
            for mk in a.marks:
                st = mk.student
                writer.writerow([course.course_code, a.assessment_name, st.roll_number if st else '', st.user.name if st and st.user else '', float(mk.obtained_marks), float(a.maximum_marks)])
        return Response(out.getvalue(), mimetype='text/csv', headers={'Content-Disposition': f'attachment; filename={course.course_code}_marks.csv'})

    # --- QR Code Attendance Check-In ---
    @app.route('/api/attendance/qr/generate', methods=['POST'])
    @role_required('Faculty', 'Admin')
    def generate_qr_attendance():
        user = get_current_user()
        data = request.get_json(silent=True) or request.form or {}
        try:
            course_id = int(data.get('course_id', 0))
            att_date = date.fromisoformat((data.get('attendance_date') or date.today().isoformat()).strip())
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Valid course_id and date required."}), 400
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found."}), 404
        if user.role == 'Faculty' and (not user.faculty_profile or course.faculty_id != user.faculty_profile.faculty_id):
            return jsonify({"status": "error", "message": "Forbidden"}), 403

        tok = secrets.token_urlsafe(20)
        expires = datetime.utcnow() + timedelta(minutes=15)
        db.session.add(AttendanceToken(
            token=tok,
            course_id=course_id,
            attendance_date=att_date,
            created_by_user_id=user.user_id,
            expires_at=expires,
        ))
        db.session.commit()
        checkin_url = url_for('qr_checkin_page', token=tok, _external=True)
        return jsonify({
            "status": "success",
            "token": tok,
            "course_code": course.course_code,
            "attendance_date": att_date.isoformat(),
            "expires_at": expires.strftime('%I:%M %p UTC'),
            "checkin_url": checkin_url,
        })

    @app.route('/attendance/qr/<token>', methods=['GET'])
    @login_required
    def qr_checkin_page(token):
        tok_obj = AttendanceToken.query.filter_by(token=token).first()
        expired = (not tok_obj) or (datetime.utcnow() > tok_obj.expires_at)
        return render_template('qr_checkin.html', token_obj=tok_obj, expired=expired)

    @app.route('/api/attendance/qr/checkin', methods=['POST'])
    @role_required('Student')
    def qr_checkin_submit():
        user = get_current_user()
        student = user.student_profile
        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404
        data = request.get_json(silent=True) or request.form or {}
        tok = (data.get('token') or '').strip()
        tok_obj = AttendanceToken.query.filter_by(token=tok).first()
        if not tok_obj:
            return jsonify({"status": "error", "message": "Invalid QR attendance token."}), 404
        if datetime.utcnow() > tok_obj.expires_at:
            return jsonify({"status": "error", "message": "This QR attendance code has expired."}), 400
        if not Enrollment.query.filter_by(student_id=student.student_id, course_id=tok_obj.course_id).first():
            return jsonify({"status": "error", "message": "You are not enrolled in this course."}), 403

        att_session = AttendanceSession.query.filter_by(course_id=tok_obj.course_id, attendance_date=tok_obj.attendance_date).first()
        if not att_session:
            att_session = AttendanceSession(course_id=tok_obj.course_id, attendance_date=tok_obj.attendance_date)
            db.session.add(att_session)
            db.session.flush()
        rec = AttendanceRecord.query.filter_by(session_id=att_session.session_id, student_id=student.student_id).first()
        if rec:
            rec.attendance_status = 'Present'
        else:
            db.session.add(AttendanceRecord(session_id=att_session.session_id, student_id=student.student_id, attendance_status='Present'))
        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Attendance marked Present for {tok_obj.course.course_code} on {tok_obj.attendance_date.isoformat()}!"
        })

    # --- Academic Calendar ---
    @app.route('/calendar', methods=['GET'])
    @login_required
    def calendar_page():
        return render_template('student_calendar.html')

    @app.route('/api/calendar', methods=['GET'])
    @login_required
    def get_calendar_events():
        user = get_current_user()
        if user.role == 'Student' and user.student_profile:
            cids = [e.course_id for e in Enrollment.query.filter_by(student_id=user.student_profile.student_id).all()]
        elif user.role == 'Faculty' and user.faculty_profile:
            cids = [c.course_id for c in Course.query.filter_by(faculty_id=user.faculty_profile.faculty_id).all()]
        else:
            cids = [c.course_id for c in Course.query.all()]

        events = []
        if cids:
            for a in Assignment.query.filter(Assignment.course_id.in_(cids)).order_by(Assignment.deadline).all():
                events.append({
                    "type": "Assignment",
                    "title": a.title,
                    "course_code": a.course.course_code if a.course else '',
                    "date": a.deadline.strftime('%Y-%m-%d'),
                    "label": a.deadline.strftime('%d %b %Y, %I:%M %p'),
                    "color": "peach",
                    "link": "/student/assignments" if user.role == 'Student' else "/faculty/assignments",
                })
            for ann in Announcement.query.filter((Announcement.course_id.is_(None)) | (Announcement.course_id.in_(cids))).order_by(Announcement.created_at.desc()).limit(25).all():
                events.append({
                    "type": ann.category,
                    "title": ann.title,
                    "course_code": ann.course.course_code if ann.course else 'ALL',
                    "date": ann.created_at.strftime('%Y-%m-%d'),
                    "label": ann.created_at.strftime('%d %b %Y'),
                    "color": "lavender" if ann.category == 'Exam' else ("mint" if ann.category == 'Holiday' else "sky"),
                    "link": "/announcements",
                })
        events.sort(key=lambda x: x['date'])
        return jsonify({"status": "success", "events": events})

    @app.route('/api/student/dashboard', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_dashboard_data():
        """Aggregates real-time personalized metrics, faculty matches, and notifications."""
        user = get_current_user()
        if user.role == 'Student':
            student = user.student_profile
        else:
            req_sid = request.args.get('student_id', type=int)
            student = db.session.get(Student, req_sid) if req_sid else Student.query.first()

        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404

        enrollments = Enrollment.query.filter_by(student_id=student.student_id).all()
        enrolled_course_ids = {en.course_id for en in enrollments}

        # Attendance summary
        total_sessions = 0
        total_attended = 0
        low_attendance_courses = []
        courses_with_faculty = []

        for en in enrollments:
            c = en.course
            if not c:
                continue
            fac = c.assigned_faculty
            if fac and fac.user:
                fac_info = {
                    "faculty_id": fac.faculty_id,
                    "name": fac.user.name,
                    "email": fac.user.email,
                    "department": fac.department,
                    "status": "Assigned"
                }
            else:
                fac_info = {
                    "faculty_id": None,
                    "name": "Faculty assignment pending",
                    "email": "",
                    "department": "",
                    "status": "Pending"
                }

            c_sessions = AttendanceSession.query.filter_by(course_id=c.course_id).all()
            c_total = len(c_sessions)
            c_att = 0
            for s in c_sessions:
                rec = AttendanceRecord.query.filter_by(session_id=s.session_id, student_id=student.student_id).first()
                if rec and rec.attendance_status in ('Present', 'Late'):
                    c_att += 1
            c_pct = round((c_att / c_total) * 100, 1) if c_total > 0 else 100.0
            total_sessions += c_total
            total_attended += c_att
            if c_total > 0 and c_pct < 75.0:
                low_attendance_courses.append(f"{c.course_code} ({c_pct}%)")

            courses_with_faculty.append({
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "attendance_percentage": c_pct,
                "faculty": fac_info
            })

        overall_att_pct = round((total_attended / total_sessions) * 100, 1) if total_sessions > 0 else 100.0

        # Marks summary
        total_obtained = 0.0
        total_maximum = 0.0
        total_assessments = 0
        recent_marks = []
        for en in enrollments:
            c = en.course
            if not c:
                continue
            for a in c.assessments:
                total_assessments += 1
                max_m = float(a.maximum_marks)
                total_maximum += max_m
                mark_rec = Mark.query.filter_by(assessment_id=a.assessment_id, student_id=student.student_id).first()
                if mark_rec:
                    obt = float(mark_rec.obtained_marks)
                    total_obtained += obt
                    pct = round((obt / max_m) * 100, 1)
                    recent_marks.append({
                        "course_code": c.course_code,
                        "assessment_name": a.assessment_name,
                        "obtained": obt,
                        "maximum": max_m,
                        "percentage": pct,
                        "grade": compute_letter_grade(pct)
                    })

        overall_marks_pct = round((total_obtained / total_maximum) * 100, 1) if total_maximum > 0 else 0.0

        # Assignments & Notifications
        now = datetime.now()
        upcoming_assignments = []
        pending_count = 0
        submitted_count = 0
        for en in enrollments:
            c = en.course
            if not c:
                continue
            for a in c.assignments:
                sub = Submission.query.filter_by(assignment_id=a.assignment_id, student_id=student.student_id).first()
                if sub:
                    submitted_count += 1
                else:
                    pending_count += 1
                upcoming_assignments.append({
                    "assignment_id": a.assignment_id,
                    "course_code": c.course_code,
                    "title": a.title,
                    "deadline_formatted": a.deadline.strftime('%b %d, %Y at %I:%M %p'),
                    "is_past_deadline": a.deadline < now,
                    "is_submitted": sub is not None,
                    "submission_status": sub.status if sub else "Pending"
                })

        upcoming_assignments.sort(key=lambda x: (x['is_submitted'], x['deadline_formatted']))

        notifications = []
        if low_attendance_courses:
            notifications.append({
                "level": "danger",
                "title": "Attendance Below 75% Threshold",
                "message": f"Immediate attention required in: {', '.join(low_attendance_courses)}."
            })
        if pending_count > 0:
            notifications.append({
                "level": "warning",
                "title": f"{pending_count} Pending Assignment(s)",
                "message": "Check your assignment deadlines and upload your solutions on time."
            })
        if not notifications:
            notifications.append({
                "level": "success",
                "title": "All Caught Up",
                "message": "Attendance is above 75% and no pending coursework alerts."
            })

        available_courses = [
            {
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "faculty_name": c.assigned_faculty.user.name if (c.assigned_faculty and c.assigned_faculty.user) else "Faculty assignment pending",
                "is_enrolled": c.course_id in enrolled_course_ids
            }
            for c in Course.query.order_by(Course.course_code.asc()).all()
        ]

        return jsonify({
            "status": "success",
            "student": {
                "student_id": student.student_id,
                "user_id": student.user_id,
                "name": student.user.name if student.user else "Student",
                "email": student.user.email if student.user else "",
                "roll_number": student.roll_number,
                "department": student.department,
                "program": student.course,
                "year_of_study": student.year_of_study,
                "section": student.section,
                "profile_picture": student.user.profile_picture if student.user else None
            },
            "metrics": {
                "enrolled_courses": len(courses_with_faculty),
                "overall_attendance": overall_att_pct,
                "overall_marks": overall_marks_pct,
                "overall_grade": compute_letter_grade(overall_marks_pct) if total_maximum > 0 else "N/A",
                "total_assessments": total_assessments,
                "pending_assignments": pending_count,
                "submitted_assignments": submitted_count
            },
            "courses_and_faculty": courses_with_faculty,
            "recent_marks": recent_marks[:6],
            "assignments": upcoming_assignments[:6],
            "notifications": notifications,
            "available_courses": available_courses
        }), 200

    @app.route('/api/student/enrollments', methods=['POST'])
    @role_required('Student')
    def student_enroll_courses():
        """Allows a logged-in student to enroll in additional existing courses without duplicates."""
        user = get_current_user()
        student = user.student_profile
        if not student:
            return jsonify({"status": "error", "message": "Student profile not found."}), 404

        data = request.get_json(silent=True) or {}
        course_ids = data.get('course_ids')
        if course_ids is None and data.get('course_id'):
            course_ids = [data.get('course_id')]

        if not course_ids or not isinstance(course_ids, list):
            return jsonify({"status": "error", "message": "Provide a list of course_ids to enroll."}), 400

        added = []
        skipped = []
        for cid_raw in course_ids:
            try:
                cid = int(cid_raw)
            except (TypeError, ValueError):
                continue
            course = db.session.get(Course, cid)
            if not course:
                return jsonify({"status": "error", "message": f"Course {cid} not found."}), 404
            existing = Enrollment.query.filter_by(student_id=student.student_id, course_id=cid).first()
            if existing:
                skipped.append(course.course_code)
            else:
                db.session.add(Enrollment(student_id=student.student_id, course_id=cid))
                added.append(course.course_code)

        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Enrolled in {len(added)} new course(s)." if added else "Already enrolled in selected course(s).",
            "added": added,
            "skipped": skipped
        }), 200

    # ==========================================================================
    # FACULTY DASHBOARD & ATTENDANCE API ENDPOINTS
    # ==========================================================================
    @app.route('/api/faculty/dashboard', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_faculty_dashboard_data():
        """Returns assigned courses and enrolled students strictly scoped to the faculty."""
        user = get_current_user()
        if user.role == 'Faculty':
            faculty = user.faculty_profile
        else:
            req_fid = request.args.get('faculty_id', type=int)
            faculty = db.session.get(Faculty, req_fid) if req_fid else Faculty.query.first()

        if not faculty:
            return jsonify({"status": "error", "message": "Faculty profile not found."}), 404

        assigned_courses = Course.query.filter_by(faculty_id=faculty.faculty_id).order_by(Course.course_code.asc()).all()
        courses_list = []
        enrolled_students = []
        total_assessments = 0
        total_assignments = 0
        total_sessions = 0
        total_pending_submissions = 0

        for c in assigned_courses:
            c_assessments = len(c.assessments)
            c_assignments = len(c.assignments)
            c_sessions_count = len(c.attendance_sessions)
            enrolled_count = len(c.enrollments)
            c_pending_submissions = sum(
                max(0, enrolled_count - len(assign.submissions))
                for assign in c.assignments
            )
            total_assessments += c_assessments
            total_assignments += c_assignments
            total_sessions += c_sessions_count
            total_pending_submissions += c_pending_submissions

            courses_list.append({
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "enrolled_count": enrolled_count,
                "assessments_count": c_assessments,
                "assignments_count": c_assignments,
                "pending_submissions": c_pending_submissions,
                "sessions_count": len(c.attendance_sessions)
            })

            c_sessions = c.attendance_sessions
            for en in c.enrollments:
                st = en.student
                if not st:
                    continue
                # Student attendance in this course
                att_count = 0
                for s in c_sessions:
                    rec = AttendanceRecord.query.filter_by(session_id=s.session_id, student_id=st.student_id).first()
                    if rec and rec.attendance_status in ('Present', 'Late'):
                        att_count += 1
                att_pct = round((att_count / len(c_sessions)) * 100, 1) if c_sessions else 100.0

                # Student marks in this course
                obt_sum = 0.0
                max_sum = 0.0
                for a in c.assessments:
                    max_sum += float(a.maximum_marks)
                    m = Mark.query.filter_by(assessment_id=a.assessment_id, student_id=st.student_id).first()
                    if m:
                        obt_sum += float(m.obtained_marks)
                marks_pct = round((obt_sum / max_sum) * 100, 1) if max_sum > 0 else None

                # Submissions count in this course
                subs_done = 0
                for assign in c.assignments:
                    if Submission.query.filter_by(assignment_id=assign.assignment_id, student_id=st.student_id).first():
                        subs_done += 1

                enrolled_students.append({
                    "student_id": st.student_id,
                    "roll_number": st.roll_number,
                    "name": st.user.name if st.user else "Student",
                    "email": st.user.email if st.user else "",
                    "section": st.section,
                    "department": st.department,
                    "program": st.course,
                    "course_id": c.course_id,
                    "course_code": c.course_code,
                    "attendance_pct": att_pct,
                    "marks_pct": marks_pct,
                    "submissions_done": subs_done,
                    "assignments_total": c_assignments
                })

        enrolled_students.sort(key=lambda r: (r['course_code'], r['roll_number']))
        unique_student_ids = {s['student_id'] for s in enrolled_students}

        return jsonify({
            "status": "success",
            "faculty": {
                "faculty_id": faculty.faculty_id,
                "user_id": faculty.user_id,
                "name": faculty.user.name if faculty.user else "Faculty",
                "email": faculty.user.email if faculty.user else "",
                "department": faculty.department
            },
            "metrics": {
                "assigned_courses": len(courses_list),
                "unique_students": len(unique_student_ids),
                "total_sessions": total_sessions,
                "total_assessments": total_assessments,
                "total_assignments": total_assignments,
                "pending_submissions": total_pending_submissions
            },
            "courses": courses_list,
            "students": enrolled_students
        }), 200

    @app.route('/api/faculty', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def list_faculty():
        """Returns faculty members scoped to current faculty, or all for Admin."""
        user = get_current_user()
        if user.role == 'Faculty' and user.faculty_profile:
            faculty_members = [user.faculty_profile]
        else:
            faculty_members = Faculty.query.all()

        data = []
        for f in faculty_members:
            data.append({
                "faculty_id": f.faculty_id,
                "user_id": f.user_id,
                "name": f.user.name if f.user else "Faculty",
                "email": f.user.email if f.user else "",
                "department": f.department
            })
        return jsonify({"status": "success", "faculty": data}), 200

    @app.route('/api/faculty/<int:faculty_id>/courses', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_faculty_courses(faculty_id):
        """Returns courses assigned to a specific faculty member (enforcing ownership)."""
        user = get_current_user()
        if user.role == 'Faculty':
            if not user.faculty_profile or user.faculty_profile.faculty_id != faculty_id:
                return jsonify({"status": "error", "message": "Forbidden: You can only access your own assigned courses."}), 403

        faculty = db.session.get(Faculty, faculty_id)
        if not faculty:
            return jsonify({"status": "error", "message": "Faculty not found"}), 404

        courses = Course.query.filter_by(faculty_id=faculty_id).all()
        result = [
            {
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "enrolled_count": len(c.enrollments)
            }
            for c in courses
        ]
        return jsonify({"status": "success", "courses": result}), 200

    @app.route('/api/courses/<int:course_id>/students', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_course_students(course_id):
        """Loads enrolled students for a selected course (strictly owned by faculty or Admin)."""
        user = get_current_user()
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found"}), 404
        if not _can_access_course(user, course):
            return jsonify({"status": "error", "message": "Forbidden: Course is not assigned to you."}), 403

        date_str = request.args.get('date', datetime.now(timezone.utc).strftime('%Y-%m-%d'))
        query_date = datetime.strptime(date_str, '%Y-%m-%d').date()

        att_session = AttendanceSession.query.filter_by(
            course_id=course_id,
            attendance_date=query_date
        ).first()

        existing_records = {}
        if att_session:
            for r in att_session.attendance_records:
                existing_records[r.student_id] = r.attendance_status

        enrollments = Enrollment.query.filter_by(course_id=course_id).all()
        students_data = []
        for en in enrollments:
            st = en.student
            marked_status = existing_records.get(st.student_id, 'Present')
            students_data.append({
                "student_id": st.student_id,
                "roll_number": st.roll_number,
                "name": st.user.name if st.user else "Student",
                "email": st.user.email if st.user else "",
                "section": st.section,
                "course": st.course,
                "department": st.department,
                "status": marked_status
            })

        students_data.sort(key=lambda s: s['roll_number'])

        return jsonify({
            "status": "success",
            "course": {
                "course_id": course.course_id,
                "course_code": course.course_code,
                "course_name": course.course_name
            },
            "attendance_date": date_str,
            "session_exists": att_session is not None,
            "students": students_data
        }), 200

    @app.route('/api/attendance/submit', methods=['POST'])
    @role_required('Faculty', 'Admin')
    def submit_attendance():
        """Saves/upserts attendance records in MySQL for an assigned course."""
        user = get_current_user()
        try:
            payload = request.get_json() or {}
            course_id = payload.get('course_id')
            date_str = payload.get('attendance_date')
            records = payload.get('records', [])

            if not course_id or not date_str or not records:
                return jsonify({
                    "status": "error",
                    "message": "Missing required fields: course_id, attendance_date, or records list."
                }), 400

            course = db.session.get(Course, int(course_id))
            if not course:
                return jsonify({"status": "error", "message": "Course not found"}), 404
            if not _can_access_course(user, course):
                return jsonify({"status": "error", "message": "Forbidden: You can only mark attendance for your assigned courses."}), 403

            attendance_date = datetime.strptime(date_str, '%Y-%m-%d').date()

            att_session = AttendanceSession.query.filter_by(
                course_id=course.course_id,
                attendance_date=attendance_date
            ).first()

            if not att_session:
                att_session = AttendanceSession(
                    course_id=course.course_id,
                    attendance_date=attendance_date
                )
                db.session.add(att_session)
                db.session.flush()

            enrolled_ids = {en.student_id for en in course.enrollments}
            saved_count = 0
            for item in records:
                student_id = item.get('student_id')
                status = item.get('status', 'Present')

                if not student_id or int(student_id) not in enrolled_ids:
                    continue
                if status not in ['Present', 'Absent', 'Late', 'Excused']:
                    continue

                record = AttendanceRecord.query.filter_by(
                    session_id=att_session.session_id,
                    student_id=int(student_id)
                ).first()

                if record:
                    record.attendance_status = status
                    record.recorded_at = datetime.now(timezone.utc)
                else:
                    db.session.add(AttendanceRecord(
                        session_id=att_session.session_id,
                        student_id=int(student_id),
                        attendance_status=status
                    ))

                saved_count += 1

            db.session.commit()

            return jsonify({
                "status": "success",
                "message": "Attendance successfully saved to MySQL.",
                "session_id": att_session.session_id,
                "records_saved": saved_count
            }), 200

        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    # ==========================================================================
    # STUDENT PORTAL & ATTENDANCE PERCENTAGE API
    # ==========================================================================
    @app.route('/api/students', methods=['GET'])
    @role_required('Student', 'Admin')
    def list_students():
        """Returns the logged-in student's profile, or all students for Admin."""
        user = get_current_user()
        if user.role == 'Student':
            students = [user.student_profile] if user.student_profile else []
        else:
            students = Student.query.all()

        data = [
            {
                "student_id": s.student_id,
                "roll_number": s.roll_number,
                "name": s.user.name if s.user else "Student",
                "email": s.user.email if s.user else "",
                "section": s.section,
                "course": s.course,
                "department": s.department,
                "year_of_study": s.year_of_study
            }
            for s in students
        ]
        return jsonify({"status": "success", "students": data}), 200

    @app.route('/api/student/<int:student_id>/attendance', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_attendance(student_id):
        """Calculates real-time attendance percentage for each enrolled course (strict ownership)."""
        user = get_current_user()
        if not _can_access_student_data(user, student_id):
            return jsonify({"status": "error", "message": "Forbidden: Cannot view another student's attendance records."}), 403

        student = db.session.get(Student, student_id)
        if not student:
            return jsonify({"status": "error", "message": "Student not found"}), 404

        enrollments = Enrollment.query.filter_by(student_id=student_id).all()
        courses_summary = []
        overall_total_sessions = 0
        overall_attended_sessions = 0

        for en in enrollments:
            course = en.course
            if not course:
                continue
            faculty_name = (
                course.assigned_faculty.user.name
                if (course.assigned_faculty and course.assigned_faculty.user)
                else "Faculty assignment pending"
            )

            sessions = AttendanceSession.query.filter_by(
                course_id=course.course_id
            ).order_by(AttendanceSession.attendance_date.desc()).all()
            total_course_sessions = len(sessions)

            session_records = []
            attended_count = 0
            present_count = 0
            absent_count = 0
            late_count = 0
            excused_count = 0

            for s in sessions:
                rec = AttendanceRecord.query.filter_by(
                    session_id=s.session_id,
                    student_id=student_id
                ).first()

                status = rec.attendance_status if rec else "Absent"
                if status == 'Present':
                    attended_count += 1
                    present_count += 1
                elif status == 'Late':
                    attended_count += 1
                    late_count += 1
                elif status == 'Excused':
                    excused_count += 1
                else:
                    absent_count += 1

                session_records.append({
                    "session_id": s.session_id,
                    "date": s.attendance_date.strftime('%Y-%m-%d'),
                    "status": status,
                    "recorded_at": rec.recorded_at.strftime('%Y-%m-%d %H:%M') if (rec and rec.recorded_at) else None
                })

            percentage = round((attended_count / total_course_sessions) * 100, 1) if total_course_sessions > 0 else 100.0
            is_below_threshold = percentage < 75.0

            overall_total_sessions += total_course_sessions
            overall_attended_sessions += attended_count

            courses_summary.append({
                "course_id": course.course_id,
                "course_code": course.course_code,
                "course_name": course.course_name,
                "faculty_name": faculty_name,
                "total_sessions": total_course_sessions,
                "attended_sessions": attended_count,
                "present_sessions": present_count,
                "absent_sessions": absent_count,
                "late_sessions": late_count,
                "excused_sessions": excused_count,
                "percentage": percentage,
                "below_threshold": is_below_threshold,
                "session_records": session_records
            })

        overall_percentage = round((overall_attended_sessions / overall_total_sessions) * 100, 1) if overall_total_sessions > 0 else 100.0
        overall_warning = (overall_percentage < 75.0) or any(c['below_threshold'] for c in courses_summary)

        return jsonify({
            "status": "success",
            "attendance_policy": "Present and Late count as attended sessions; Absent and Excused do not increment attended sessions.",
            "student": {
                "student_id": student.student_id,
                "roll_number": student.roll_number,
                "name": student.user.name if student.user else "Student",
                "section": student.section,
                "course": student.course,
                "department": student.department
            },
            "overall": {
                "total_sessions": overall_total_sessions,
                "total_attended": overall_attended_sessions,
                "percentage": overall_percentage,
                "warning_active": overall_warning
            },
            "courses": courses_summary
        }), 200

    # ==========================================================================
    # INTERNAL MARKS API ENDPOINTS
    # ==========================================================================
    @app.route('/api/courses/<int:course_id>/assessments', methods=['GET', 'POST'])
    @role_required('Faculty', 'Admin')
    def handle_course_assessments(course_id):
        """Lists or creates assessments for an assigned course."""
        user = get_current_user()
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found"}), 404
        if not _can_access_course(user, course):
            return jsonify({"status": "error", "message": "Forbidden: Course is not assigned to you."}), 403

        if request.method in ('GET', 'HEAD'):
            assessments = Assessment.query.filter_by(course_id=course_id).order_by(Assessment.created_at.asc()).all()
            result = [
                {
                    "assessment_id": a.assessment_id,
                    "assessment_name": a.assessment_name,
                    "maximum_marks": float(a.maximum_marks),
                    "marks_entered_count": len(a.marks)
                }
                for a in assessments
            ]
            return jsonify({"status": "success", "assessments": result}), 200

        try:
            data = request.get_json() or {}
            name = (data.get('assessment_name') or '').strip()
            max_marks = data.get('maximum_marks')

            if not name or max_marks is None or float(max_marks) <= 0:
                return jsonify({"status": "error", "message": "Valid assessment name and positive maximum marks are required."}), 400

            duplicate = Assessment.query.filter(
                Assessment.course_id == course_id,
                db.func.lower(Assessment.assessment_name) == name.lower()
            ).first()
            if duplicate:
                return jsonify({"status": "error", "message": f"Assessment '{name}' already exists for this course."}), 409

            assessment = Assessment(
                course_id=course_id,
                assessment_name=name,
                maximum_marks=float(max_marks)
            )
            db.session.add(assessment)
            db.session.commit()

            return jsonify({
                "status": "success",
                "message": "Assessment created successfully",
                "assessment": {
                    "assessment_id": assessment.assessment_id,
                    "assessment_name": assessment.assessment_name,
                    "maximum_marks": float(assessment.maximum_marks)
                }
            }), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    @app.route('/api/assessments/<int:assessment_id>/marks', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_assessment_marks(assessment_id):
        """Loads enrolled students and current marks for an assessment (strict course ownership)."""
        user = get_current_user()
        assessment = db.session.get(Assessment, assessment_id)
        if not assessment:
            return jsonify({"status": "error", "message": "Assessment not found"}), 404

        course = assessment.course
        if not _can_access_course(user, course):
            return jsonify({"status": "error", "message": "Forbidden: Assessment belongs to another faculty's course."}), 403

        enrollments = Enrollment.query.filter_by(course_id=course.course_id).all()
        existing_marks = {m.student_id: float(m.obtained_marks) for m in assessment.marks}

        students_data = []
        for en in enrollments:
            st = en.student
            students_data.append({
                "student_id": st.student_id,
                "roll_number": st.roll_number,
                "name": st.user.name if st.user else "Student",
                "email": st.user.email if st.user else "",
                "section": st.section,
                "obtained_marks": existing_marks.get(st.student_id, None)
            })

        students_data.sort(key=lambda s: s['roll_number'])

        return jsonify({
            "status": "success",
            "assessment": {
                "assessment_id": assessment.assessment_id,
                "assessment_name": assessment.assessment_name,
                "maximum_marks": float(assessment.maximum_marks),
                "course_id": course.course_id,
                "course_code": course.course_code,
                "course_name": course.course_name
            },
            "students": students_data
        }), 200

    @app.route('/api/assessments/<int:assessment_id>/marks/save', methods=['POST'])
    @role_required('Faculty', 'Admin')
    def save_assessment_marks(assessment_id):
        """Enters or updates internal marks for enrolled students in an assigned course."""
        user = get_current_user()
        try:
            assessment = db.session.get(Assessment, assessment_id)
            if not assessment:
                return jsonify({"status": "error", "message": "Assessment not found"}), 404
            if not _can_access_course(user, assessment.course):
                return jsonify({"status": "error", "message": "Forbidden: Assessment belongs to another faculty's course."}), 403

            payload = request.get_json() or {}
            marks_list = payload.get('marks', [])
            if not marks_list:
                return jsonify({"status": "error", "message": "No marks provided."}), 400

            enrolled_ids = {en.student_id for en in assessment.course.enrollments}
            max_allowed = float(assessment.maximum_marks)
            saved_count = 0

            for item in marks_list:
                student_id = item.get('student_id')
                obtained_raw = item.get('obtained_marks')
                if student_id is None or obtained_raw is None or int(student_id) not in enrolled_ids:
                    continue

                obtained = float(obtained_raw)
                if obtained < 0 or obtained > max_allowed:
                    return jsonify({
                        "status": "error",
                        "message": f"Marks {obtained} out of bounds (allowed: 0 to {max_allowed}) for student ID {student_id}."
                    }), 400

                mark_rec = Mark.query.filter_by(
                    assessment_id=assessment_id,
                    student_id=int(student_id)
                ).first()

                if mark_rec:
                    mark_rec.obtained_marks = obtained
                    mark_rec.updated_at = datetime.now(timezone.utc)
                else:
                    db.session.add(Mark(
                        assessment_id=assessment_id,
                        student_id=int(student_id),
                        obtained_marks=obtained
                    ))
                saved_count += 1

            db.session.commit()
            return jsonify({
                "status": "success",
                "message": "Marks successfully saved and updated in MySQL.",
                "records_saved": saved_count
            }), 200
        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    @app.route('/api/student/<int:student_id>/marks', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_marks(student_id):
        """Calculates and returns subject-wise marks and percentages for the authorized student."""
        user = get_current_user()
        if not _can_access_student_data(user, student_id):
            return jsonify({"status": "error", "message": "Forbidden: Cannot view another student's marks."}), 403

        student = db.session.get(Student, student_id)
        if not student:
            return jsonify({"status": "error", "message": "Student not found"}), 404

        enrollments = Enrollment.query.filter_by(student_id=student_id).all()
        courses_marks = []
        overall_total_obtained = 0.0
        overall_total_maximum = 0.0

        for en in enrollments:
            course = en.course
            if not course:
                continue
            faculty_name = (
                course.assigned_faculty.user.name
                if (course.assigned_faculty and course.assigned_faculty.user)
                else "Faculty assignment pending"
            )

            assessments = Assessment.query.filter_by(course_id=course.course_id).all()
            assessments_detail = []
            course_obtained = 0.0
            course_maximum = 0.0

            for a in assessments:
                mark_rec = Mark.query.filter_by(
                    assessment_id=a.assessment_id,
                    student_id=student_id
                ).first()

                max_m = float(a.maximum_marks)
                course_maximum += max_m

                if mark_rec:
                    obtained_m = float(mark_rec.obtained_marks)
                    course_obtained += obtained_m
                    pct = round((obtained_m / max_m) * 100, 1)
                    graded_on = (
                        mark_rec.updated_at.strftime('%Y-%m-%d') if mark_rec.updated_at
                        else (mark_rec.created_at.strftime('%Y-%m-%d') if mark_rec.created_at else None)
                    )
                else:
                    obtained_m = None
                    pct = None
                    graded_on = None

                assessments_detail.append({
                    "assessment_id": a.assessment_id,
                    "assessment_name": a.assessment_name,
                    "maximum_marks": max_m,
                    "obtained_marks": obtained_m,
                    "percentage": pct,
                    "grade": compute_letter_grade(pct) if pct is not None else "Pending",
                    "graded_on": graded_on
                })

            course_pct = round((course_obtained / course_maximum) * 100, 1) if course_maximum > 0 else 0.0
            overall_total_obtained += course_obtained
            overall_total_maximum += course_maximum

            courses_marks.append({
                "course_id": course.course_id,
                "course_code": course.course_code,
                "course_name": course.course_name,
                "faculty_name": faculty_name,
                "total_obtained": round(course_obtained, 2),
                "total_maximum": round(course_maximum, 2),
                "percentage": course_pct,
                "grade": compute_letter_grade(course_pct) if course_maximum > 0 else "N/A",
                "assessments": assessments_detail
            })

        overall_pct = round((overall_total_obtained / overall_total_maximum) * 100, 1) if overall_total_maximum > 0 else 0.0

        return jsonify({
            "status": "success",
            "student": {
                "student_id": student.student_id,
                "roll_number": student.roll_number,
                "name": student.user.name if student.user else "Student",
                "section": student.section,
                "course": student.course,
                "department": student.department
            },
            "overall": {
                "total_obtained": round(overall_total_obtained, 2),
                "total_maximum": round(overall_total_maximum, 2),
                "percentage": overall_pct,
                "grade": compute_letter_grade(overall_pct) if overall_total_maximum > 0 else "N/A"
            },
            "courses": courses_marks
        }), 200

    # ==========================================================================
    # ASSIGNMENT & SUBMISSION API ENDPOINTS & FILE TRANSFERS
    # ==========================================================================
    def format_time_remaining(deadline_dt):
        now = datetime.now()
        if deadline_dt < now:
            diff = now - deadline_dt
            days = diff.days
            hours = diff.seconds // 3600
            return f"Closed ({days}d {hours}h ago)" if days > 0 else f"Closed ({hours}h ago)"
        diff = deadline_dt - now
        days = diff.days
        hours = diff.seconds // 3600
        mins = (diff.seconds % 3600) // 60
        if days > 0:
            return f"{days}d {hours}h remaining"
        if hours > 0:
            return f"{hours}h {mins}m remaining"
        return f"{mins} minutes remaining!"

    @app.route('/download/assignment/<int:assignment_id>', methods=['GET'])
    @login_required
    def download_assignment_instructions(assignment_id):
        """Allows authorized students, assigned faculty, and Admin to download instructions."""
        user = get_current_user()
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment or not assignment.file_location:
            abort(404, description="Assignment instruction file not found.")

        authorized = False
        if user.role == 'Admin':
            authorized = True
        elif user.role == 'Faculty' and user.faculty_profile:
            authorized = (assignment.course.faculty_id == user.faculty_profile.faculty_id)
        elif user.role == 'Student' and user.student_profile:
            authorized = Enrollment.query.filter_by(
                student_id=user.student_profile.student_id,
                course_id=assignment.course_id
            ).first() is not None

        if not authorized:
            abort(403, description="Forbidden: You are not enrolled in or assigned to this course.")

        filename = os.path.basename(assignment.file_location)
        try:
            stream, mime, dl_name = retrieve_file_stream('assignments', filename)
            return send_file(stream, mimetype=mime, as_attachment=True, download_name=dl_name)
        except FileNotFoundError:
            fallback_content = (
                f"=== ASSIGNMENT INSTRUCTIONS ===\n\n"
                f"Title: {assignment.title}\n"
                f"Course: {assignment.course.course_code} - {assignment.course.course_name}\n"
                f"Deadline: {assignment.deadline}\n\n"
                f"Description / Guidelines:\n{assignment.description}\n\n"
                f"Please submit your completed project before the deadline.\n"
            ).encode('utf-8')
            return send_file(io.BytesIO(fallback_content), mimetype='text/plain', as_attachment=True, download_name=f"{filename}.txt")

    @app.route('/download/submission/<int:submission_id>', methods=['GET'])
    @login_required
    def download_student_submission(submission_id):
        """Allows submission owner student, course faculty, or Admin to download submission file."""
        user = get_current_user()
        submission = db.session.get(Submission, submission_id)
        if not submission or not submission.submission_file:
            abort(404, description="Submission file not found.")

        authorized = False
        if user.role == 'Admin':
            authorized = True
        elif user.role == 'Student' and user.student_profile:
            authorized = (submission.student_id == user.student_profile.student_id)
        elif user.role == 'Faculty' and user.faculty_profile:
            authorized = (submission.assignment.course.faculty_id == user.faculty_profile.faculty_id)

        if not authorized:
            abort(403, description="Forbidden: You do not have permission to download this submission.")

        filename = os.path.basename(submission.submission_file)
        try:
            stream, mime, dl_name = retrieve_file_stream('submissions', filename)
            return send_file(stream, mimetype=mime, as_attachment=True, download_name=dl_name)
        except FileNotFoundError:
            fallback_content = (
                f"=== STUDENT SUBMISSION ARCHIVE ===\n\n"
                f"Student: {submission.student.user.name} ({submission.student.roll_number})\n"
                f"Assignment: {submission.assignment.title}\n"
                f"Submission Date: {submission.submission_date}\n"
                f"Status: {submission.status}\n\n"
                f"Completed assignment artifacts and solution code.\n"
            ).encode('utf-8')
            return send_file(io.BytesIO(fallback_content), mimetype='text/plain', as_attachment=True, download_name=f"{filename}.txt")

    @app.route('/api/courses/<int:course_id>/assignments', methods=['GET', 'POST'])
    @role_required('Faculty', 'Admin')
    def handle_course_assignments(course_id):
        """Lists or creates assignments for a course (strictly owned by faculty or Admin)."""
        user = get_current_user()
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found"}), 404
        if not _can_access_course(user, course):
            return jsonify({"status": "error", "message": "Forbidden: Course is not assigned to you."}), 403

        if request.method in ('GET', 'HEAD'):
            assignments = Assignment.query.filter_by(course_id=course_id).order_by(Assignment.deadline.asc()).all()
            enrolled_count = len(course.enrollments)
            now = datetime.now()
            result = [
                {
                    "assignment_id": a.assignment_id,
                    "title": a.title,
                    "description": a.description or "",
                    "deadline": a.deadline.isoformat(),
                    "deadline_formatted": a.deadline.strftime('%b %d, %Y at %I:%M %p'),
                    "is_past_deadline": a.deadline < now,
                    "time_remaining": format_time_remaining(a.deadline),
                    "file_location": a.file_location,
                    "submissions_count": len(a.submissions),
                    "enrolled_count": enrolled_count
                }
                for a in assignments
            ]
            return jsonify({"status": "success", "course_id": course_id, "assignments": result}), 200

        try:
            title = request.form.get('title', '').strip()
            description = request.form.get('description', '').strip()
            deadline_str = request.form.get('deadline', '').strip()

            if not title or not deadline_str:
                return jsonify({"status": "error", "message": "Title and deadline are required."}), 400

            try:
                if 'T' in deadline_str:
                    deadline_dt = datetime.strptime(deadline_str, '%Y-%m-%dT%H:%M')
                else:
                    deadline_dt = datetime.strptime(deadline_str, '%Y-%m-%d %H:%M:%S')
            except ValueError:
                return jsonify({"status": "error", "message": "Invalid deadline format. Use YYYY-MM-DDTHH:MM."}), 400

            saved_filename = None
            if 'instructions_file' in request.files:
                file = request.files['instructions_file']
                if file and file.filename != '':
                    if not allowed_file(file.filename):
                        return jsonify({"status": "error", "message": "Unsupported instruction file format."}), 400
                    sec_name = secure_filename(file.filename)
                    if not sec_name:
                        return jsonify({"status": "error", "message": "Invalid instruction filename."}), 400
                    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                    saved_filename = f"c{course_id}_{timestamp}_{sec_name}"
                    save_uploaded_file(file, 'assignments', saved_filename)

            assignment = Assignment(
                course_id=course_id,
                title=title,
                description=description,
                deadline=deadline_dt,
                file_location=saved_filename
            )
            db.session.add(assignment)
            db.session.commit()

            return jsonify({
                "status": "success",
                "message": "Assignment created successfully with instructions.",
                "assignment": {
                    "assignment_id": assignment.assignment_id,
                    "title": assignment.title,
                    "deadline": assignment.deadline.isoformat()
                }
            }), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    @app.route('/api/assignments/<int:assignment_id>/submissions', methods=['GET'])
    @role_required('Faculty', 'Admin')
    def get_assignment_submissions(assignment_id):
        """Returns all student submissions for an assignment (strict course ownership)."""
        user = get_current_user()
        assignment = db.session.get(Assignment, assignment_id)
        if not assignment:
            return jsonify({"status": "error", "message": "Assignment not found"}), 404

        course = assignment.course
        if not _can_access_course(user, course):
            return jsonify({"status": "error", "message": "Forbidden: Assignment belongs to another faculty's course."}), 403

        enrolled_count = len(course.enrollments)
        submissions_data = []
        for s in assignment.submissions:
            st = s.student
            submissions_data.append({
                "submission_id": s.submission_id,
                "student_id": st.student_id,
                "roll_number": st.roll_number,
                "name": st.user.name if st.user else "Student",
                "email": st.user.email if st.user else "",
                "section": st.section,
                "submission_date": s.submission_date.strftime('%b %d, %Y at %I:%M %p'),
                "status": s.status,
                "has_file": bool(s.submission_file)
            })

        submissions_data.sort(key=lambda s: s['roll_number'])

        return jsonify({
            "status": "success",
            "assignment_id": assignment.assignment_id,
            "title": assignment.title,
            "enrolled_count": enrolled_count,
            "submissions": submissions_data
        }), 200

    @app.route('/api/student/<int:student_id>/assignments', methods=['GET'])
    @role_required('Student', 'Admin')
    def get_student_assignments(student_id):
        """Returns all course assignments for the authorized student."""
        user = get_current_user()
        if not _can_access_student_data(user, student_id):
            return jsonify({"status": "error", "message": "Forbidden: Cannot view another student's assignments."}), 403

        student = db.session.get(Student, student_id)
        if not student:
            return jsonify({"status": "error", "message": "Student not found"}), 404

        enrollments = Enrollment.query.filter_by(student_id=student_id).all()
        now = datetime.now()
        assignments_list = []

        for en in enrollments:
            course = en.course
            if not course:
                continue
            faculty_name = (
                course.assigned_faculty.user.name
                if (course.assigned_faculty and course.assigned_faculty.user)
                else "Faculty assignment pending"
            )

            for a in course.assignments:
                sub = Submission.query.filter_by(
                    assignment_id=a.assignment_id,
                    student_id=student_id
                ).first()

                sub_file_name = os.path.basename(sub.submission_file) if (sub and sub.submission_file) else None
                assignments_list.append({
                    "assignment_id": a.assignment_id,
                    "course_id": course.course_id,
                    "course_code": course.course_code,
                    "course_name": course.course_name,
                    "faculty_name": faculty_name,
                    "title": a.title,
                    "description": a.description or "",
                    "deadline": a.deadline.isoformat(),
                    "deadline_formatted": a.deadline.strftime('%b %d, %Y at %I:%M %p'),
                    "is_past_deadline": a.deadline < now,
                    "time_remaining": format_time_remaining(a.deadline),
                    "file_location": a.file_location,
                    "is_submitted": sub is not None,
                    "submission_id": sub.submission_id if sub else None,
                    "submission_date": sub.submission_date.strftime('%b %d, %Y at %I:%M %p') if sub else None,
                    "submission_status": sub.status if sub else None,
                    "submission_file_name": sub_file_name
                })

        assignments_list.sort(key=lambda a: (a['is_submitted'], a['deadline']))

        return jsonify({
            "status": "success",
            "student": {
                "student_id": student.student_id,
                "roll_number": student.roll_number,
                "name": student.user.name if student.user else "Student"
            },
            "assignments": assignments_list
        }), 200

    @app.route('/api/assignments/<int:assignment_id>/submit', methods=['POST'])
    @role_required('Student', 'Admin')
    def submit_student_assignment(assignment_id):
        """Student uploads completed assignment file (enforcing ownership and enrollment)."""
        user = get_current_user()
        try:
            assignment = db.session.get(Assignment, assignment_id)
            if not assignment:
                return jsonify({"status": "error", "message": "Assignment not found"}), 404

            if user.role == 'Student':
                if not user.student_profile:
                    return jsonify({"status": "error", "message": "Student profile not found."}), 404
                student = user.student_profile
                req_sid = request.form.get('student_id')
                if req_sid and int(req_sid) != student.student_id:
                    return jsonify({"status": "error", "message": "Forbidden: Cannot submit on behalf of another student."}), 403
            else:
                req_sid = request.form.get('student_id')
                if not req_sid:
                    return jsonify({"status": "error", "message": "student_id is required."}), 400
                student = db.session.get(Student, int(req_sid))
                if not student:
                    return jsonify({"status": "error", "message": "Student not found"}), 404

            # Verify student is enrolled in this assignment's course
            enrolled = Enrollment.query.filter_by(
                student_id=student.student_id,
                course_id=assignment.course_id
            ).first()
            if not enrolled:
                return jsonify({"status": "error", "message": "Forbidden: You are not enrolled in this course."}), 403

            if 'submission_file' not in request.files:
                return jsonify({"status": "error", "message": "No submission file uploaded."}), 400

            file = request.files['submission_file']
            if not file or file.filename == '':
                return jsonify({"status": "error", "message": "Selected file is empty."}), 400
            if not allowed_file(file.filename):
                return jsonify({"status": "error", "message": "Unsupported file type."}), 400

            sec_filename = secure_filename(file.filename)
            if not sec_filename:
                return jsonify({"status": "error", "message": "Invalid submission filename."}), 400
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            saved_name = f"sub_{assignment_id}_s{student.student_id}_{timestamp}_{sec_filename}"
            save_uploaded_file(file, 'submissions', saved_name)

            now = datetime.now()
            status = 'Late' if now > assignment.deadline else 'Submitted'

            submission = Submission.query.filter_by(
                assignment_id=assignment_id,
                student_id=student.student_id
            ).first()

            if submission:
                submission.submission_file = saved_name
                submission.submission_date = now
                submission.status = status
            else:
                submission = Submission(
                    assignment_id=assignment_id,
                    student_id=student.student_id,
                    submission_file=saved_name,
                    submission_date=now,
                    status=status
                )
                db.session.add(submission)

            db.session.commit()

            return jsonify({
                "status": "success",
                "message": f"Assignment submitted successfully! Status: {status}",
                "submission": {
                    "submission_id": submission.submission_id,
                    "status": submission.status,
                    "submission_file": saved_name,
                    "submission_date": submission.submission_date.strftime('%b %d, %Y at %I:%M %p')
                }
            }), 200

        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    # ==========================================================================
    # ADMIN PORTAL API ENDPOINTS (STRICTLY ADMIN-ONLY)
    # ==========================================================================
    @app.route('/api/admin/overview', methods=['GET'])
    @role_required('Admin')
    def admin_overview():
        """Returns system-wide statistics, students, faculty, and course allocations."""
        total_students = Student.query.count()
        total_faculty = Faculty.query.count()
        total_courses = Course.query.count()
        total_enrollments = Enrollment.query.count()
        total_assignments = Assignment.query.count()

        # Attendance average across recorded records
        all_att = AttendanceRecord.query.all()
        if all_att:
            present_att = sum(1 for r in all_att if r.attendance_status in ('Present', 'Late'))
            avg_att = round((present_att / len(all_att)) * 100, 1)
        else:
            avg_att = 100.0

        # Marks average across recorded marks
        all_marks = Mark.query.all()
        if all_marks:
            pcts = [
                (float(m.obtained_marks) / float(m.assessment.maximum_marks)) * 100
                for m in all_marks if m.assessment and float(m.assessment.maximum_marks) > 0
            ]
            avg_marks = round(sum(pcts) / len(pcts), 1) if pcts else 0.0
        else:
            avg_marks = 0.0

        # Students list (never expose password_hash!)
        students_list = []
        for s in Student.query.all():
            u = s.user
            students_list.append({
                "student_id": s.student_id,
                "user_id": s.user_id,
                "name": u.name if u else "Student",
                "email": u.email if u else "",
                "is_active": bool(u.is_active) if u else False,
                "roll_number": s.roll_number,
                "department": s.department,
                "program": s.course,
                "year_of_study": s.year_of_study,
                "section": s.section,
                "enrolled_courses": [en.course.course_code for en in s.enrollments if en.course],
                "enrolled_course_ids": [en.course.course_id for en in s.enrollments if en.course]
            })

        # Faculty list (never expose password_hash!)
        faculty_list = []
        for f in Faculty.query.all():
            u = f.user
            assigned = f.courses.all()
            faculty_list.append({
                "faculty_id": f.faculty_id,
                "user_id": f.user_id,
                "name": u.name if u else "Faculty",
                "email": u.email if u else "",
                "is_active": bool(u.is_active) if u else False,
                "department": f.department,
                "assigned_courses": [c.course_code for c in assigned],
                "assigned_count": len(assigned)
            })

        # Courses list
        courses_list = []
        for c in Course.query.order_by(Course.course_code.asc()).all():
            fac = c.assigned_faculty
            courses_list.append({
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "faculty_id": c.faculty_id,
                "faculty_name": fac.user.name if (fac and fac.user) else "Faculty assignment pending",
                "enrolled_count": len(c.enrollments)
            })

        return jsonify({
            "status": "success",
            "metrics": {
                "total_students": total_students,
                "total_faculty": total_faculty,
                "total_courses": total_courses,
                "total_enrollments": total_enrollments,
                "total_assignments": total_assignments,
                "avg_attendance": avg_att,
                "avg_marks": avg_marks
            },
            "students": students_list,
            "faculty": faculty_list,
            "courses": courses_list
        }), 200

    @app.route('/api/admin/courses', methods=['POST'])
    @role_required('Admin')
    def admin_create_course():
        """Allows Admin to create a new course and optionally assign faculty."""
        data = request.get_json(silent=True) or {}
        code = (data.get('course_code') or '').strip().upper()
        name = (data.get('course_name') or '').strip()
        faculty_id = data.get('faculty_id')

        if not code or not name:
            return jsonify({"status": "error", "message": "Course code and course name are required."}), 400

        if Course.query.filter_by(course_code=code).first():
            return jsonify({"status": "error", "message": f"Course code '{code}' already exists."}), 409

        fac_id_val = None
        if faculty_id not in (None, '', 'null'):
            try:
                fac_id_int = int(faculty_id)
            except (ValueError, TypeError):
                return jsonify({"status": "error", "message": "Invalid faculty_id format."}), 400
            fac = db.session.get(Faculty, fac_id_int)
            if not fac:
                return jsonify({"status": "error", "message": "Selected faculty not found."}), 404
            fac_id_val = fac.faculty_id

        course = Course(course_code=code, course_name=name, faculty_id=fac_id_val)
        db.session.add(course)
        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Course {code} created successfully.",
            "course": {
                "course_id": course.course_id,
                "course_code": course.course_code,
                "course_name": course.course_name,
                "faculty_id": course.faculty_id
            }
        }), 201

    @app.route('/api/admin/courses/<int:course_id>/assign-faculty', methods=['POST'])
    @role_required('Admin')
    def admin_assign_faculty_to_course(course_id):
        """Assigns or unassigns a faculty member to a course."""
        course = db.session.get(Course, course_id)
        if not course:
            return jsonify({"status": "error", "message": "Course not found."}), 404

        data = request.get_json(silent=True) or {}
        faculty_id = data.get('faculty_id')

        if faculty_id in (None, '', 'null'):
            course.faculty_id = None
            db.session.commit()
            return jsonify({
                "status": "success",
                "message": f"{course.course_code} set to 'Faculty assignment pending'."
            }), 200

        try:
            faculty_int = int(faculty_id)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid faculty_id format."}), 400

        faculty = db.session.get(Faculty, faculty_int)
        if not faculty:
            return jsonify({"status": "error", "message": "Faculty member not found."}), 404

        course.faculty_id = faculty.faculty_id
        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Assigned {faculty.user.name} to {course.course_code}."
        }), 200

    @app.route('/api/admin/faculty', methods=['POST'])
    @role_required('Admin')
    def admin_create_faculty():
        """Allows Admin to add a new Faculty account safely."""
        data = request.get_json(silent=True) or {}
        name = (data.get('name') or '').strip()
        email = (data.get('email') or '').strip().lower()
        department = (data.get('department') or '').strip()
        password = data.get('password') or ''

        if not name or not email or not department or not password:
            return jsonify({"status": "error", "message": "Name, email, department, and password are required."}), 400

        ok_pwd, pwd_msg = validate_password_policy(password)
        if not ok_pwd:
            return jsonify({"status": "error", "message": pwd_msg}), 400

        if User.query.filter_by(email=email).first():
            return jsonify({"status": "error", "message": "An account with this email already exists."}), 409

        try:
            u = User(name=name, email=email, role='Faculty', is_active=True)
            u.set_password(password)
            db.session.add(u)
            db.session.flush()

            f = Faculty(user_id=u.user_id, department=department)
            db.session.add(f)
            db.session.commit()

            return jsonify({
                "status": "success",
                "message": f"Faculty member {name} added successfully.",
                "faculty": {
                    "faculty_id": f.faculty_id,
                    "user_id": u.user_id,
                    "name": u.name,
                    "email": u.email,
                    "department": f.department
                }
            }), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({"status": "error", "message": str(e)}), 500

    @app.route('/api/admin/users/<int:user_id>/toggle-active', methods=['POST'])
    @role_required('Admin')
    def admin_toggle_user_active(user_id):
        """Activates or deactivates a user account (prevents self-lockout)."""
        current = get_current_user()
        if current.user_id == user_id:
            return jsonify({"status": "error", "message": "Cannot deactivate your own admin account."}), 400

        target = db.session.get(User, user_id)
        if not target:
            return jsonify({"status": "error", "message": "User not found."}), 404

        target.is_active = not bool(target.is_active)
        db.session.commit()
        state_label = "activated" if target.is_active else "deactivated"
        return jsonify({
            "status": "success",
            "message": f"Account {target.email} {state_label}.",
            "is_active": target.is_active
        }), 200

    @app.route('/api/admin/users/<int:user_id>/reset-password', methods=['POST'])
    @role_required('Admin')
    def admin_reset_user_password(user_id):
        """Local/university admin password recovery endpoint."""
        target = db.session.get(User, user_id)
        if not target:
            return jsonify({"status": "error", "message": "User not found."}), 404

        data = request.get_json(silent=True) or {}
        new_password = data.get('new_password') or ''
        ok_pwd, pwd_msg = validate_password_policy(new_password)
        if not ok_pwd:
            return jsonify({"status": "error", "message": pwd_msg}), 400

        target.set_password(new_password)
        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Password reset successfully for {target.email}."
        }), 200

    @app.route('/api/admin/enrollments', methods=['POST'])
    @role_required('Admin')
    def admin_manage_enrollment():
        """Allows Admin to enroll or unenroll a student in a course safely."""
        data = request.get_json(silent=True) or {}
        student_id = data.get('student_id')
        course_id = data.get('course_id')
        action = (data.get('action') or 'enroll').strip().lower()

        if not student_id or not course_id:
            return jsonify({"status": "error", "message": "student_id and course_id are required."}), 400

        try:
            st_int = int(student_id)
            c_int = int(course_id)
        except (ValueError, TypeError):
            return jsonify({"status": "error", "message": "Invalid student_id or course_id."}), 400

        student = db.session.get(Student, st_int)
        course = db.session.get(Course, c_int)
        if not student or not course:
            return jsonify({"status": "error", "message": "Student or course not found."}), 404

        existing = Enrollment.query.filter_by(student_id=student.student_id, course_id=course.course_id).first()

        if action == 'unenroll':
            if not existing:
                return jsonify({"status": "error", "message": "Enrollment record does not exist."}), 404
            db.session.delete(existing)
            db.session.commit()
            return jsonify({
                "status": "success",
                "message": f"Removed {student.user.name} from {course.course_code}."
            }), 200

        if existing:
            return jsonify({"status": "error", "message": f"{student.user.name} is already enrolled in {course.course_code}."}), 409

        db.session.add(Enrollment(student_id=student.student_id, course_id=course.course_id))
        db.session.commit()
        return jsonify({
            "status": "success",
            "message": f"Enrolled {student.user.name} in {course.course_code}."
        }), 201

    # ==========================================================================
    # ERROR HANDLERS & FAVICON
    # ==========================================================================
    @app.route('/favicon.ico')
    def favicon():
        return '', 204

    @app.errorhandler(404)
    def handle_404(err):
        if wants_json_response():
            return jsonify({"status": "error", "message": "Resource not found."}), 404
        return render_template(
            'error.html',
            code=404,
            title="Page Not Found",
            message="The requested academic portal resource could not be found."
        ), 404

    @app.errorhandler(413)
    def handle_413(err):
        msg = "Uploaded file exceeds the maximum allowed request size (25 MB)."
        if wants_json_response():
            return jsonify({"status": "error", "message": msg}), 413
        return render_template('error.html', code=413, title="File Too Large", message=msg), 413

    @app.errorhandler(500)
    def handle_500(err):
        db.session.rollback()
        msg = "An internal server error occurred while processing your request."
        if wants_json_response():
            return jsonify({"status": "error", "message": msg}), 500
        return render_template('error.html', code=500, title="Internal Server Error", message=msg), 500

    # ==========================================================================
    # HEALTH & DIAGNOSTIC ENDPOINTS
    # ==========================================================================
    @app.route('/api/health', methods=['GET'])
    def health_check():
        """Verify server status and live database connectivity across MySQL/PostgreSQL/SQLite."""
        try:
            db.session.execute(text("SELECT 1"))
            dialect = db.engine.dialect.name
            if dialect == 'sqlite':
                version_result = db.session.execute(text("SELECT sqlite_version()")).scalar()
                database_name = "sqlite_demo"
            else:
                version_result = db.session.execute(text("SELECT VERSION()")).scalar()
                database_name = db.session.execute(text("SELECT DATABASE()")).scalar() if dialect == 'mysql' else dialect
            return jsonify({
                "status": "healthy",
                "database_connection": "connected",
                "database_dialect": dialect,
                "mysql_version": version_result,
                "current_database": database_name
            }), 200
        except Exception:
            return jsonify({
                "status": "unhealthy",
                "database_connection": "disconnected"
            }), 500

    @app.route('/api/stats', methods=['GET'])
    @role_required('Admin')
    def get_stats():
        """Returns aggregate record counts (Admin-only, no private user details)."""
        try:
            stats = {
                "users": User.query.count(),
                "students": Student.query.count(),
                "faculty": Faculty.query.count(),
                "courses": Course.query.count(),
                "enrollments": Enrollment.query.count(),
                "attendance_sessions": AttendanceSession.query.count(),
                "attendance_records": AttendanceRecord.query.count(),
                "assessments": Assessment.query.count(),
                "marks": Mark.query.count(),
                "assignments": Assignment.query.count(),
                "submissions": Submission.query.count()
            }
            return jsonify({"status": "success", "counts": stats}), 200
        except Exception:
            return jsonify({"status": "error", "message": "Unable to retrieve statistics."}), 500

    @app.cli.command("check-connection")
    def check_connection():
        """CLI command to test MySQL connection: flask check-connection"""
        try:
            db.session.execute(text("SELECT 1"))
            version = db.session.execute(text("SELECT VERSION()")).scalar()
            print(f"[OK] Successfully connected to MySQL server! Version: {version}")
        except Exception as e:
            print(f"[ERROR] Failed to connect to MySQL: {e}")

    @app.cli.command("reset-password")
    @click.argument("email")
    @click.argument("new_password")
    def reset_password_cli(email, new_password):
        """Local password recovery CLI: flask reset-password <email> <new_password>"""
        target = User.query.filter_by(email=email.strip().lower()).first()
        if not target:
            print(f"[ERROR] No user found with email: {email}")
            return
        ok_pwd, pwd_msg = validate_password_policy(new_password)
        if not ok_pwd:
            print(f"[ERROR] {pwd_msg}")
            return
        target.set_password(new_password)
        db.session.commit()
        print(f"[OK] Password updated successfully for {target.email} ({target.role}).")

    return app


def _bootstrap_cloud_database_if_empty(flask_app):
    """Safely initialize schema and sample showcase data on an empty PaaS database when AUTO_INIT_DB=true."""
    from datetime import date, timedelta
    os.makedirs(flask_app.instance_path, exist_ok=True)
    with flask_app.app_context():
        if db.engine.dialect.name == 'sqlite':
            db.session.execute(text("PRAGMA journal_mode=WAL"))
            db.session.execute(text("PRAGMA synchronous=NORMAL"))
        db.create_all()
        if User.query.count() > 0:
            # Idempotently ensure the two extended catalog courses exist on already-seeded DBs
            fac1_u_existing = User.query.filter_by(email="rsmith@university.edu").first()
            fac2_u_existing = User.query.filter_by(email="sjenkins@university.edu").first()
            fac1_id = fac1_u_existing.faculty_profile.faculty_id if fac1_u_existing and fac1_u_existing.faculty_profile else None
            fac2_id = fac2_u_existing.faculty_profile.faculty_id if fac2_u_existing and fac2_u_existing.faculty_profile else None
            added_any = False
            for code, cname, fid in [
                ("CS304", "Operating Systems", fac1_id),
                ("IT402", "Web Technologies & APIs", fac2_id),
            ]:
                if not Course.query.filter_by(course_code=code).first():
                    db.session.add(Course(course_code=code, course_name=cname, faculty_id=fid))
                    added_any = True
            if added_any:
                db.session.commit()
            db.session.remove()
            db.engine.dispose()
            return

        seed_pwd = os.getenv("DEMO_DEFAULT_PASSWORD") or secrets.token_urlsafe(12)
        admin_u = User(name="System Administrator", email="admin@university.edu", role="Admin", is_active=True)
        admin_u.set_password(seed_pwd)
        fac1_u = User(name="Dr. Robert Smith", email="rsmith@university.edu", role="Faculty", is_active=True)
        fac1_u.set_password(seed_pwd)
        fac2_u = User(name="Prof. Sarah Jenkins", email="sjenkins@university.edu", role="Faculty", is_active=True)
        fac2_u.set_password(seed_pwd)
        stu1_u = User(name="Alice Johnson", email="alice.j@student.university.edu", role="Student", is_active=True)
        stu1_u.set_password(seed_pwd)
        stu2_u = User(name="Bob Williams", email="bob.w@student.university.edu", role="Student", is_active=True)
        stu2_u.set_password(seed_pwd)
        db.session.add_all([admin_u, fac1_u, fac2_u, stu1_u, stu2_u])
        db.session.flush()

        fac1 = Faculty(user_id=fac1_u.user_id, department="Computer Science & Engineering")
        fac2 = Faculty(user_id=fac2_u.user_id, department="Information Technology")
        db.session.add_all([fac1, fac2])
        db.session.flush()

        stu1 = Student(user_id=stu1_u.user_id, roll_number="CS2026-001", section="A", course="B.Tech Computer Science", department="Computer Science & Engineering", year_of_study=3)
        stu2 = Student(user_id=stu2_u.user_id, roll_number="CS2026-002", section="A", course="B.Tech Computer Science", department="Computer Science & Engineering", year_of_study=3)
        db.session.add_all([stu1, stu2])
        db.session.flush()

        c1 = Course(course_code="CS401", course_name="Cloud Computing Architecture", faculty_id=fac1.faculty_id)
        c2 = Course(course_code="CS302", course_name="Database Management Systems", faculty_id=fac1.faculty_id)
        c3 = Course(course_code="IT305", course_name="Distributed Systems & Security", faculty_id=fac2.faculty_id)
        c4 = Course(course_code="CS304", course_name="Operating Systems", faculty_id=fac1.faculty_id)
        c5 = Course(course_code="IT402", course_name="Web Technologies & APIs", faculty_id=fac2.faculty_id)
        db.session.add_all([c1, c2, c3, c4, c5])
        db.session.flush()

        db.session.add_all([
            Enrollment(student_id=stu1.student_id, course_id=c1.course_id),
            Enrollment(student_id=stu1.student_id, course_id=c2.course_id),
            Enrollment(student_id=stu2.student_id, course_id=c1.course_id),
            Enrollment(student_id=stu2.student_id, course_id=c2.course_id),
        ])

        s1 = AttendanceSession(course_id=c1.course_id, attendance_date=date.today() - timedelta(days=3))
        s2 = AttendanceSession(course_id=c1.course_id, attendance_date=date.today() - timedelta(days=1))
        db.session.add_all([s1, s2])
        db.session.flush()
        db.session.add_all([
            AttendanceRecord(session_id=s1.session_id, student_id=stu1.student_id, attendance_status="Present"),
            AttendanceRecord(session_id=s2.session_id, student_id=stu1.student_id, attendance_status="Present"),
            AttendanceRecord(session_id=s1.session_id, student_id=stu2.student_id, attendance_status="Absent"),
            AttendanceRecord(session_id=s2.session_id, student_id=stu2.student_id, attendance_status="Present"),
        ])

        a1 = Assessment(course_id=c1.course_id, assessment_name="Internal Test 1", maximum_marks=50.0)
        a2 = Assessment(course_id=c2.course_id, assessment_name="Midterm Evaluation", maximum_marks=50.0)
        db.session.add_all([a1, a2])
        db.session.flush()
        db.session.add_all([
            Mark(assessment_id=a1.assessment_id, student_id=stu1.student_id, obtained_marks=44.0),
            Mark(assessment_id=a2.assessment_id, student_id=stu1.student_id, obtained_marks=41.0),
        ])

        db.session.add_all([
            Assignment(course_id=c1.course_id, title="AWS VPC & Load Balancer Design", description="Document public/private subnet routing.", deadline=datetime.now() + timedelta(days=7)),
            Assignment(course_id=c2.course_id, title="Relational Schema Normalization", description="Normalize sample tables to 3NF.", deadline=datetime.now() + timedelta(days=5)),
        ])
        db.session.commit()
        db.session.remove()
        db.engine.dispose()


app = create_app()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=not getattr(Config, 'IS_PRODUCTION', False))
