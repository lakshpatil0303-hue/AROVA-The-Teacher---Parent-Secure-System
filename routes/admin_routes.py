from flask import Blueprint, render_template, request, redirect, session, url_for, flash
import secrets
import string
import shutil
import os

from Database.models import db, Admin, Teacher, Parent, Chat, Student
from services import face_service
from routes.decorators import admin_required
from services import rate_limit

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/login", methods=["GET", "POST"])
def admin_login():

    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        limit_key = f"alogin:{request.remote_addr}"
        if rate_limit.blocked(limit_key, 8, 600):
            flash("Too many failed attempts. Please wait a few minutes and try again.", "error")
            return redirect(url_for("admin.admin_login"))

        admin = Admin.query.filter_by(username=username).first()

        if not admin or not admin.check_password(password or ""):
            rate_limit.hit(limit_key)
            flash("Invalid admin credentials", "error")
            return redirect(url_for("admin.admin_login"))

        rate_limit.reset(limit_key)
        session.clear()
        session["id"] = admin.id
        session["name"] = admin.username
        session["role"] = "admin"
        session.permanent = True

        return redirect(url_for("admin.dashboard"))

    return render_template("admin_login.html")


@admin_bp.route("/dashboard")
@admin_required
def dashboard():

    pending_teachers = Teacher.query.filter_by(approved=False).all()
    approved_teachers = Teacher.query.filter_by(approved=True).all()
    parents = Parent.query.all()

    return render_template(
        "admin_dashboard.html",
        pending_teachers=pending_teachers,
        approved_teachers=approved_teachers,
        parents=parents
    )


@admin_bp.route("/approve-teacher/<int:teacher_id>", methods=["POST"])
@admin_required
def approve_teacher(teacher_id):

    teacher = Teacher.query.get(teacher_id)
    if teacher:
        teacher.approved = True
        db.session.commit()
        flash(f"{teacher.name} approved", "success")

    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/reset-teacher-password/<int:teacher_id>", methods=["POST"])
@admin_required
def reset_teacher_password(teacher_id):

    teacher = Teacher.query.get(teacher_id)
    if not teacher:
        flash("Teacher not found", "error")
        return redirect(url_for("admin.dashboard"))

    temp_password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(10))
    teacher.set_password(temp_password)
    db.session.commit()

    flash(
        f"New temporary password for {teacher.name}: {temp_password} "
        "— share this with them directly; they should change it after logging in.",
        "success"
    )
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/reject-teacher/<int:teacher_id>", methods=["POST"])
@admin_required
def reject_teacher(teacher_id):

    teacher = Teacher.query.get(teacher_id)
    if teacher:
        db.session.delete(teacher)
        db.session.commit()
        flash("Teacher registration rejected and removed", "success")

    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/delete-teacher/<int:teacher_id>", methods=["POST"])
@admin_required
def delete_teacher(teacher_id):

    teacher = Teacher.query.get(teacher_id)
    if not teacher:
        flash("Teacher not found", "error")
        return redirect(url_for("admin.dashboard"))

    name = teacher.name

    # Clean up their chat history too — role-qualified since Teacher and
    # Parent ids can numerically collide (they're separate tables).
    Chat.query.filter(
        ((Chat.sender_id == teacher_id) & (Chat.sender_role == "teacher")) |
        ((Chat.receiver_id == teacher_id) & (Chat.receiver_role == "teacher"))
    ).delete(synchronize_session=False)

    db.session.delete(teacher)
    db.session.commit()

    flash(f"Removed teacher {name}", "success")
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/delete-parent/<int:parent_id>", methods=["POST"])
@admin_required
def delete_parent(parent_id):

    parent = Parent.query.get(parent_id)
    if not parent:
        flash("Parent not found", "error")
        return redirect(url_for("admin.dashboard"))

    name = parent.name
    phone = parent.phone

    # Clean up chat history, linked student records, and registered face
    # samples — otherwise a future registration reusing this phone number
    # would silently inherit this parent's old face data.
    Chat.query.filter(
        ((Chat.sender_id == parent_id) & (Chat.sender_role == "parent")) |
        ((Chat.receiver_id == parent_id) & (Chat.receiver_role == "parent"))
    ).delete(synchronize_session=False)

    Student.query.filter_by(parent_phone=phone).delete(synchronize_session=False)

    face_service.delete_enrollment(phone)   # stored face embeddings + any half-finished registration

    db.session.delete(parent)
    db.session.commit()

    flash(f"Removed parent {name}", "success")
    return redirect(url_for("admin.dashboard"))
