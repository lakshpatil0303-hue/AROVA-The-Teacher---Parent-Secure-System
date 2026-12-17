import cv2
import time
import os

def capture_face(phone):

    cap = cv2.VideoCapture(0)

    face_cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
    )

    print("Look at camera. Capturing in 2 seconds...")

    time.sleep(2)  # allow autofocus

    best_face = None
    max_area = 0

    start_time = time.time()

    while time.time() - start_time < 3:  # capture for 3 seconds
        ret, frame = cap.read()
        if not ret:
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(gray, 1.1, 5)

        for (x, y, w, h) in faces:
            area = w * h

            if area > max_area:
                max_area = area
                best_face = frame[y:y+h, x:x+w]

    cap.release()
    cv2.destroyAllWindows()

    if best_face is None:
        print("Face not captured properly")
        return False

    os.makedirs("faces", exist_ok=True)

    save_path = f"faces/{phone}.jpg"
    best_face = cv2.resize(best_face, (300, 300))

    cv2.imwrite(save_path, best_face)

    print("Face registered successfully")

    return True