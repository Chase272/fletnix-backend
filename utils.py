from datetime import datetime, timedelta,timezone
from jose import JWTError, jwt
from config import ACCESS_TOKEN_EXPIRE_TIME, SECRET_KEY, ALGORITHM


def create_access_token(data: dict, expiry_time: timedelta | None = None):
  to_encode = data.copy()
  now = datetime.now(timezone.utc)
  if expiry_time:
    expire = datetime.now(timezone.utc) + expiry_time
  else:
        expire = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_TIME)
  to_encode.update({"exp": int(expire.timestamp())})
  encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
  return encoded_jwt



def get_user_from_db(db, email:str):

    return db.find_one({"email": email})


