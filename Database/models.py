from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

class Parent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    phone = db.Column(db.String(10), unique=True)
    role = db.Column(db.String(20), default="parent")  # NEW FIELD
class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    teacher_id = db.Column(db.String(20), unique=True, nullable=False)  # LOGIN ID
    name = db.Column(db.String(100), nullable=False)

    phone = db.Column(db.String(15), unique=True, nullable=False)  # CHAT ONLY

    password = db.Column(db.String(255), nullable=False)  # stores a hashed password

    role = db.Column(db.String(20), default="teacher")
    approved = db.Column(db.Boolean, default=False)  # gate: must be approved by an admin to log in

    def set_password(self, raw_password):
        self.password = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password, raw_password)


class Admin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)  # hashed
    role = db.Column(db.String(20), default="admin")

    def set_password(self, raw_password):
        self.password = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password, raw_password)


class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, nullable=False)
    total_Lectures = db.Column(db.Integer, default=0)
    present_Lectures = db.Column(db.Integer, default=0)
class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100))
    parent_phone = db.Column(db.String(10))
class Notice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(500))
    
from datetime import datetime
class Chat(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    sender_id = db.Column(db.Integer)
    receiver_id = db.Column(db.Integer)

    sender_role = db.Column(db.String(20))
    receiver_role = db.Column(db.String(20))

    message = db.Column(db.Text)
    seen = db.Column(db.Boolean, default=False)

    timestamp = db.Column(db.DateTime, default=datetime.utcnow)