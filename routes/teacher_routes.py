from flask import Blueprint, render_template, request, redirect, flash, session, url_for
from routes.decorators import teacher_required
from Database.models import db, Attendance, Student, Notice, Parent, Chat

teacher_bp = Blueprint("teacher", __name__, url_prefix="/teacher")


# DASHBOARD

@teacher_bp.route("/dashboard")
@teacher_required
def teacher_dashboard():

    teacher_id = session.get("id")
    parents = Parent.query.all()

    parent_list = []
    for parent in parents:
        unread = Chat.query.filter_by(
            sender_id=parent.id,
            sender_role="parent",
            receiver_id=teacher_id,
            receiver_role="teacher",
            seen=False
        ).count()
        parent_list.append({"parent": parent, "unread": unread})

    return render_template(
        "teacher_dashboard.html",
        parent_list=parent_list
    )


# NOTICE PAGE (VIEW + POST)
@teacher_bp.route("/notices", methods=["GET", "POST"])
@teacher_required
def manage_notices():

    if request.method == "POST":
        message = (request.form.get("message") or "").strip()

        if len(message) > 500:
            flash("A notice can be at most 500 characters", "error")
            return redirect(url_for("teacher.manage_notices"))

        if message:
            notice = Notice(message=message)
            db.session.add(notice)
            db.session.commit()
            flash("Notice posted successfully")

        return redirect(url_for("teacher.manage_notices"))

    notices = Notice.query.order_by(Notice.id.desc()).all()

    return render_template("teacher_notices.html", notices=notices)


# DELETE NOTICE
@teacher_bp.route("/delete-notice/<int:id>", methods=["POST"])
@teacher_required
def delete_notice(id):

    notice = Notice.query.get(id)

    if notice:
        db.session.delete(notice)
        db.session.commit()
        flash("Notice deleted")

    return redirect(url_for("teacher.manage_notices"))

@teacher_bp.route("/add-student", methods=["GET", "POST"])
@teacher_required
def add_student():

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        parent_phone = request.form.get("parent_phone", "").strip()

        if not name or not parent_phone:
            flash("Name and parent are required", "error")
            return redirect(url_for("teacher.add_student"))

        parent = Parent.query.filter_by(phone=parent_phone).first()
        if not parent:
            flash("That parent isn't registered", "error")
            return redirect(url_for("teacher.add_student"))

        student = Student(name=name, parent_phone=parent_phone)
        db.session.add(student)
        db.session.commit()

        flash(f"Added {name}", "success")
        return redirect(url_for("teacher.add_student"))

    parents = Parent.query.all()
    students = Student.query.all()

    return render_template("add_student.html", parents=parents, students=students)


@teacher_bp.route("/add-attendance", methods=["GET", "POST"])
@teacher_required
def add_attendance():

    students = Student.query.all()

    if request.method == "POST":
        try:
            student_id = int(request.form.get("student_id", ""))
            present_Lectures = int(request.form.get("present_Lectures", ""))
            total_Lectures = int(request.form.get("total_Lectures", ""))
        except (TypeError, ValueError):
            flash("Choose a student and enter whole numbers for both lecture counts", "error")
            return redirect(url_for("teacher.add_attendance"))

        if db.session.get(Student, student_id) is None:
            flash("That student doesn't exist", "error")
            return redirect(url_for("teacher.add_attendance"))

        if not (0 <= present_Lectures <= total_Lectures <= 10000):
            flash("Present lectures must be between 0 and the total number of lectures", "error")
            return redirect(url_for("teacher.add_attendance"))

        record = Attendance.query.filter_by(student_id=student_id).first()

        if record:
            record.present_Lectures = present_Lectures
            record.total_Lectures = total_Lectures
        else:
            record = Attendance(
                student_id=student_id,
                present_Lectures=present_Lectures,
                total_Lectures=total_Lectures
            )
            db.session.add(record)

        db.session.commit()
        flash("Attendance Updated", "success")
        return redirect(url_for("teacher.teacher_dashboard"))

    return render_template("add_attendance.html", students=students)


@teacher_bp.route("/attendance-report")
@teacher_required
def attendance_report():

    records = Attendance.query.all()

    data = []

    for r in records:
        student = Student.query.get(r.student_id)
        if student:
            data.append({
                "name": student.name,
                "present": r.present_Lectures,
                "total": r.total_Lectures
            })

    return render_template("attendance_report.html", data=data)


@teacher_bp.route("/attendance-analytics")
@teacher_required
def attendance_analytics():

    records = Attendance.query.all()
    students = Student.query.all()

    student_names = []
    attendance_percent = []

    for record in records:
        student = Student.query.get(record.student_id)
        if student and record.total_Lectures > 0:
            student_names.append(student.name)
            percent = (record.present_Lectures / record.total_Lectures) * 100
            attendance_percent.append(round(percent, 2))

    return render_template(
        "attendance_analytics.html",
        names=student_names,
        data=attendance_percent
    )
from Database.models import Chat, Parent

@teacher_bp.route("/chats")
@teacher_required
def teacher_chat_list():

    teacher_id = session.get("id")

    parents = Parent.query.all()

    chat_list = []

    for parent in parents:

        unread = Chat.query.filter_by(
            sender_id=parent.id,
            sender_role="parent",
            receiver_id=teacher_id,
            receiver_role="teacher",
            seen=False
        ).count()

        chat_list.append({
            "parent": parent,
            "unread": unread
        })

    return render_template("teacher_chat_list.html", chats=chat_list)   

@teacher_bp.route("/chat/<int:parent_id>")
@teacher_required
def teacher_chat(parent_id):

    teacher_id = session.get("id")

    parent = Parent.query.get_or_404(parent_id)

    messages = Chat.query.filter(
        ((Chat.sender_id == teacher_id) & (Chat.sender_role == "teacher") &
         (Chat.receiver_id == parent_id) & (Chat.receiver_role == "parent")) |
        ((Chat.sender_id == parent_id) & (Chat.sender_role == "parent") &
         (Chat.receiver_id == teacher_id) & (Chat.receiver_role == "teacher"))
    ).order_by(Chat.timestamp).all()

    return render_template(
        "teacher_chat.html",
        parent=parent,
        messages=messages
    )