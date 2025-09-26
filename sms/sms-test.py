import africastalking

username = "musagen12"
# api_key = "atsk_4c74757421a967b450be1f9c79fd01bee981645799c86c76e8ed371e0aa2b94b98f2cc8a"
api_key = "atsk_29bfba36f29f47b1949a0325c7d04d1105c8c496b698b80c0b3ba334d82fc127ea947358"


try:
    sms = africastalking.SMSService(username, api_key)
    response = sms.send("Hello from sandbox!", ["+254794477190"])
    print(response)
except Exception as e:
    print("Error:", e)
