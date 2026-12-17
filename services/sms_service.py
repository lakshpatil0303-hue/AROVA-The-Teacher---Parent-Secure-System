"""
SMS delivery for AROVA's OTP flow.

Uses Twilio when credentials are configured (config/secrets.env). If they
aren't set — e.g. local development — falls back to printing the OTP to the
console so you can still test the flow without a Twilio account.
"""

from config.config import Config


def send_otp(phone, otp):
    """Sends the OTP to `phone`. Returns True if a real SMS was sent,
    False if it fell back to console logging."""

    if Config.TWILIO_SID and Config.TWILIO_AUTH_TOKEN and Config.TWILIO_FROM_NUMBER:
        try:
            from twilio.rest import Client

            client = Client(Config.TWILIO_SID, Config.TWILIO_AUTH_TOKEN)
            client.messages.create(
                body=f"Your AROVA verification code is {otp}. It expires in 5 minutes.",
                from_=Config.TWILIO_FROM_NUMBER,
                to=f"+91{phone}"  # adjust country code prefix as needed
            )
            return True

        except Exception as e:
            # Don't let a delivery failure crash registration — log it and
            # fall through to console so the flow can still be tested/debugged.
            print(f"[sms_service] Twilio send failed: {e}")

    print(f"[sms_service] (no SMS provider configured) OTP for {phone}: {otp}")
    return False
