from datetime import datetime

from flask import session
from flask_socketio import emit, join_room

from Database.models import db, Chat, Parent, Teacher

MAX_MESSAGE_LENGTH = 1000


def _identity():
    """Who is on this socket, according to the SERVER-SIDE login session.

    Returns (role, id) or None. The browser never gets to say who it is - the
    previous version trusted sender_id/sender_role sent by the client, so
    anyone with a socket could join any conversation or send as anyone."""

    role, uid = session.get("role"), session.get("id")
    if not uid:
        return None

    if role == "parent" and session.get("face_verified"):
        return ("parent", uid) if db.session.get(Parent, uid) else None

    if role == "teacher":
        teacher = db.session.get(Teacher, uid)
        return ("teacher", uid) if teacher and teacher.approved else None

    return None


def _peer(my_role, data):
    """Validates the other party named by the client. A parent can only talk
    to an approved teacher and a teacher only to a parent. Returns
    (peer_role, peer_id) or None."""

    try:
        peer_id = int((data or {}).get("peer_id"))
    except (TypeError, ValueError):
        return None

    if my_role == "parent":
        ok = Teacher.query.filter_by(id=peer_id, approved=True).first() is not None
        return ("teacher", peer_id) if ok else None

    ok = db.session.get(Parent, peer_id) is not None
    return ("parent", peer_id) if ok else None


def _room_name(my_role, my_id, peer_role, peer_id):
    """Canonical room for a parent<->teacher pair. Both sides compute the
    same name. Role-qualified because Parent.id and Teacher.id come from
    separate sequences and WILL collide."""

    parent_id, teacher_id = (my_id, peer_id) if my_role == "parent" else (peer_id, my_id)
    return f"room_parent{parent_id}_teacher{teacher_id}"


def register_socket_events(socketio):
    """Registers all chat Socket.IO handlers. Called once from app.py.

    Security model: every event derives the sender from the login session,
    validates the peer, and only ever emits into the private room for that
    exact parent<->teacher pair."""

    @socketio.on("connect")
    def handle_connect():
        # Returning False rejects the connection: not signed in, no chat.
        if _identity() is None:
            return False

    @socketio.on("join_room")
    def handle_join(data):
        me = _identity()
        if me is None:
            return
        peer = _peer(me[0], data)
        if peer is None:
            return
        join_room(_room_name(me[0], me[1], peer[0], peer[1]))

    @socketio.on("send_message")
    def handle_send_message(data):
        me = _identity()
        if me is None:
            return
        peer = _peer(me[0], data)
        if peer is None:
            return

        message = str((data or {}).get("message", "")).strip()[:MAX_MESSAGE_LENGTH]
        if not message:
            return

        chat = Chat(
            sender_id=me[1], sender_role=me[0],
            receiver_id=peer[1], receiver_role=peer[0],
            message=message,
            timestamp=datetime.utcnow(),
        )
        db.session.add(chat)
        db.session.commit()

        emit("receive_message", {
            "sender_id": me[1],
            "sender_role": me[0],
            "message": message,
        }, room=_room_name(me[0], me[1], peer[0], peer[1]))

    @socketio.on("message_seen")
    def handle_seen(data):
        """The signed-in user opened the thread with `peer_id`: mark the
        peer's messages TO them as seen, and tell the peer's open window."""

        me = _identity()
        if me is None:
            return
        peer = _peer(me[0], data)
        if peer is None:
            return

        unseen = Chat.query.filter_by(
            sender_id=peer[1], sender_role=peer[0],
            receiver_id=me[1], receiver_role=me[0],
            seen=False,
        ).all()
        for chat in unseen:
            chat.seen = True
        db.session.commit()

        emit("seen_update", {"reader_id": me[1], "reader_role": me[0]},
             room=_room_name(me[0], me[1], peer[0], peer[1]))
