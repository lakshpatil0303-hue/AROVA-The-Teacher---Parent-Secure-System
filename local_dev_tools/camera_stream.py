import cv2
import numpy as np
import time

result_status = "pending"   # global state

def generate_frames(phone):

    global result_status
    result_status = "pending"

    saved_image_path = f"faces/{phone}.jpg"
    saved_face = cv2.imread(saved_image_path)

    if saved_face is None:
        result_status = "failed"
        return

    cap = cv2.VideoCapture(0)

    face_cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )

    total_time = 15
    start_time = time.time()
    match_start = None

    while True:
        success, frame = cap.read()
        if not success:
            break

        frame = cv2.flip(frame, 1)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        faces = face_cascade.detectMultiScale(gray, 1.1, 5)

        elapsed_total = time.time() - start_time
        remaining = int(total_time - elapsed_total)

        if elapsed_total >= total_time:
            result_status = "failed"
            break

        if len(faces) > 0:
            x, y, w, h = faces[0]
            live_face = frame[y:y+h, x:x+w]

            cv2.rectangle(frame, (x, y), (x+w, y+h), (255, 0, 0), 2)

            saved_resized = cv2.resize(saved_face, (200, 200))
            live_resized = cv2.resize(live_face, (200, 200))

            diff = cv2.absdiff(saved_resized, live_resized)
            score = np.mean(diff)

            if score < 50:
                if match_start is None:
                    match_start = time.time()

                match_elapsed = time.time() - match_start

                cv2.putText(frame,
                            f"Matching: {int(match_elapsed)}/15s",
                            (x, y+h+30),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.8, (0,255,0), 2)

                if match_elapsed >= 15:
                    result_status = "success"
                    break
            else:
                match_start = None

        cv2.putText(frame,
                    f"Time Left: {remaining}s",
                    (20, 40),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1, (255,255,0), 2)

        ret, buffer = cv2.imencode('.jpg', frame)
        frame = buffer.tobytes()

        yield (b'--frame\r\n'
               b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')

    cap.release()