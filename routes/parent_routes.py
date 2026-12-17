from flask import Blueprint, render_template, session, redirect
from routes.decorators import parent_required
from Database.models import Teacher, Chat, Notice, Student, Attendance

parent_bp = Blueprint("parent", __name__)


@parent_bp.route("/parent/dashboard")
@parent_required
def parent_dashboard():

    parent_id = session.get("id")
    phone = session.get("phone")

    teachers = Teacher.query.filter_by(approved=True).all()

    teacher_list = []
    for teacher in teachers:
        unread = Chat.query.filter_by(
            sender_id=teacher.id,
            sender_role="teacher",
            receiver_id=parent_id,
            receiver_role="parent",
            seen=False
        ).count()
        teacher_list.append({"teacher": teacher, "unread": unread})

    notices = Notice.query.order_by(Notice.id.desc()).all()

    # A parent can have several children, so show each one's attendance.
    children = [
        {"student": student,
         "attendance": Attendance.query.filter_by(student_id=student.id).first()}
        for student in Student.query.filter_by(parent_phone=phone).order_by(Student.name).all()
    ]

    return render_template(
        "parent_dashboard.html",
        teacher_list=teacher_list,
        notices=notices,
        children=children
    )

@parent_bp.route("/chats")
@parent_required
def parent_chat_list():

    parent_id = session.get("id")

    teachers = Teacher.query.filter_by(approved=True).all()

    chat_list = []

    for teacher in teachers:

        # unread messages
        unread = Chat.query.filter_by(
            sender_id=teacher.id,
            sender_role="teacher",
            receiver_id=parent_id,
            receiver_role="parent",
            seen=False
        ).count()

        # last message
        last_msg = Chat.query.filter(
            ((Chat.sender_id == teacher.id) & (Chat.sender_role == "teacher") &
             (Chat.receiver_id == parent_id) & (Chat.receiver_role == "parent")) |
            ((Chat.sender_id == parent_id) & (Chat.sender_role == "parent") &
             (Chat.receiver_id == teacher.id) & (Chat.receiver_role == "teacher"))
        ).order_by(Chat.timestamp.desc()).first()

        chat_list.append({
            "teacher_id": teacher.id,
            "teacher_name": teacher.name,
            "last_message": last_msg.message if last_msg else "No messages yet",
            "unread": unread
        })

    return render_template(
        "parent_chat_list.html",
        chats=chat_list
    )

@parent_bp.route("/chat/<int:teacher_id>")
@parent_required
def parent_chat(teacher_id):

    parent_id = session.get("id")

    teacher = Teacher.query.filter_by(id=teacher_id, approved=True).first_or_404()

    messages = Chat.query.filter(
        ((Chat.sender_id == parent_id) & (Chat.sender_role == "parent") &
         (Chat.receiver_id == teacher_id) & (Chat.receiver_role == "teacher")) |
        ((Chat.sender_id == teacher_id) & (Chat.sender_role == "teacher") &
         (Chat.receiver_id == parent_id) & (Chat.receiver_role == "parent"))
    ).order_by(Chat.timestamp).all()

    return render_template(
        "parent_chat.html",
        teacher=teacher,
        messages=messages
    )