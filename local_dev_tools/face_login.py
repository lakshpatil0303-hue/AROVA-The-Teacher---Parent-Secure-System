import cv2
import numpy as np
import time

def match_face(phone):

    saved_image_path = f"faces/{phone}.jpg"
    saved_face = cv2.imread(saved_image_path)

    if saved_face is None:
        return False

    cap = cv2.VideoCapture(0)

    face_cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )

    total_time_limit = 15   # total allowed time
    start_time = time.time()

    match_duration = 0
    last_match_time = None
    access_granted = False

    while True:
        ret, frame = cap.read()
        if not ret:
            continue

        frame = cv2.flip(frame, 1)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        faces = face_cascade.detectMultiScale(gray, 1.1, 5)

        elapsed_total = time.time() - start_time
        remaining_total = int(total_time_limit - elapsed_total)

        # If total 15 sec finished → deny
        if elapsed_total >= total_time_limit:
            break

        if len(faces) > 0:
            x, y, w, h = faces[0]
            live_face = frame[y:y+h, x:x+w]

            cv2.rectangle(frame, (x, y), (x+w, y+h), (255, 0, 0), 2)

            saved_resized = cv2.resize(saved_face, (200, 200))
            live_resized = cv2.resize(live_face, (200, 200))

            difference = cv2.absdiff(saved_resized, live_resized)
            score = np.mean(difference)

            if score < 50:
                if last_match_time is None:
                    last_match_time = time.time()

                match_duration = time.time() - last_match_time

                cv2.putText(frame,
                            f"Matching: {int(match_duration)}/15s",
                            (x, y + h + 30),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.8, (0, 255, 0), 2)

                if match_duration >= 15:
                    access_granted = True
                    break
            else:
                last_match_time = None
                cv2.putText(frame,
                            "Face Not Matched",
                            (x, y + h + 30),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.8, (0, 0, 255), 2)

        else:
            last_match_time = None
            cv2.putText(frame,
                        "No Face Detected",
                        (20, 40),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        1, (0, 0, 255), 2)

        # Show total countdown on top
        cv2.putText(frame,
                    f"Time Left: {remaining_total}s",
                    (20, 80),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1, (255, 255, 0), 2)

        cv2.imshow("AROVA Secure Face Login", frame)

        if cv2.waitKey(1) & 0xFF == 27:
            break

    # Show final result for 2 seconds
    result_text = "ACCESS GRANTED" if access_granted else "ACCESS DENIED"
    result_color = (0, 255, 0) if access_granted else (0, 0, 255)

    for _ in range(60):
        ret, frame = cap.read()
        if not ret:
            break

        frame = cv2.flip(frame, 1)

        cv2.putText(frame,
                    result_text,
                    (100, 200),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1.5,
                    result_color,
                    3)

        cv2.imshow("AROVA Secure Face Login", frame)
        cv2.waitKey(30)

    cap.release()
    cv2.destroyAllWindows()

    return access_granted