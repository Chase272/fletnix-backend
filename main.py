from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
import os 
from pymongo import MongoClient , errors
import bcrypt
import re
from pydantic import BaseModel
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBasic,HTTPBasicCredentials, OAuth2PasswordBearer ,OAuth2PasswordRequestForm
from jose import JWTError, jwt
from jwt.exceptions import InvalidTokenError
from datetime import datetime, timedelta,timezone


app = FastAPI(title="Fletnix Backend")
uri = os.getenv("MONGO_URI")
security = HTTPBasic()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = os.getenv("ALGORITHM")
ACCESS_TOKEN_EXPIRE_MINUTES = 30


class User(BaseModel):
    email: str | None = None
    password: str | None = None
    age: int | None = None


# For Decoding JWT token

try:

    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    db = client["fletnix"]
    users = db["users"]
    shows_collection = db["netflix_titles"]
except errors.ServerSelectionTimeoutError:
    raise HTTPException(status_code=503, detail="Failed to connect to MongoDB cluster")
except Exception as e:
    raise HTTPException(status_code=500, detail=f"MongoDB connection error: {str(e)}")


# --- CORS ---
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
class RegisterRequest(BaseModel):
    email: str
    password: str
    age: int


class LoginRequest(BaseModel):
    email: str
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str

def create_access_token(data: dict, expiry_time: timedelta | None = None):
  to_encode = data.copy()
  now = datetime.now(timezone.utc)
  if expiry_time:
    expire = datetime.now(timezone.utc) + expiry_time
  else:
        expire = now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
  to_encode.update({"exp": int(expire.timestamp())})
  encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
  return encoded_jwt



def get_user_from_db(db, email:str):

    return db.find_one({"email": email})



@app.middleware("http")
async def auth_middleware(request: Request, next):
    if request.method == "OPTIONS" or request.url.path in ["/", "/register", "/token"]:
        return await next(request)
    
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return JSONResponse(status_code=401, content={"detail": "Missing token"})

    token = auth_header.split(" ")[1]
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        request.state.user = payload
    except JWTError:
        return JSONResponse(status_code=401, content={"detail": "Invalid token"})
    
    return await next(request)

@app.get("/", tags=["General"])
def read_root():
    """Simple check to confirm that the backend is running."""
    return {"message": "Fletnix Backend is deployed and running!"}


# ---------------- Register ----------------
@app.post("/register", tags=["Authentication"])
async def register(request: RegisterRequest):
    """Register a new user with email, password, and age."""
    email = request.email
    password = request.password
    age = request.age

    if users.find_one({"email": email}):
        raise HTTPException(400, "Email already exists")

    hashed_pw = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
    users.insert_one({"email": email, "password": hashed_pw, "age": age, "watchlist": []})
    return {"message": "User registered successfully"}


@app.post("/token")
async def login_for_access_token(
    request: LoginRequest
) -> Token:
    user = get_user_from_db(users,request.email)

    if not user or not bcrypt.checkpw(request.password.encode(), user["password"].encode()):
        raise HTTPException(
            status_code=401,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"email": user["email"],"age":user["age"]}, expiry_time=access_token_expires
    )
    return Token(access_token=access_token, token_type="bearer")



# --- GET /shows ---
@app.get("/titles")
def get_all_shows(request:Request,type:str = "all", page:int = 1, limit:int = 15,):
    """
    Fetch all titles. If 'age' is provided and user < 18,
    exclude shows rated 'R'.
    """
    age = request.state.user["age"]

    limit = 15
    skip = (page-1)*limit
    query = {}
    if age is not None and age < 18:
        query["rating"] = {"$ne": "R"}  
    if type != "All":
        query["type"] = "TV Show" if type == "TV" else "Movie"
    
    total = shows_collection.count_documents(query)
    print(shows_collection.find(query, {"_id": 0}))
    titles = list(shows_collection.find(query, {"_id": 0}).skip(skip).limit(limit))  
    if not titles:
        raise HTTPException(status_code=404, detail="No shows found")

    return {"total": total, "page": page, "limit": limit, "data": titles}



# --- GET show details by show_id ---
@app.get("/titles/details/{show_id}")
def get_show_details(show_id: str,request:Request):
    """
    Fetch detailed info for a single title by its show_id (e.g. s1, s2, ...).
    Returns all metadata fields.
    """
    filter = {"show_id":show_id}
    age = request.state.user.get("age", 0)

    if age is not None and age < 18:
        filter["rating"] = {"$ne": "R"} 
    
    show = shows_collection.find_one({"show_id": show_id}, {"_id": 0})
    
    if not show:
        raise HTTPException(status_code=404, detail=f"Show with id '{show_id}' not found")
    return show

# --- GET user watchlist ---
@app.get("/titles/watchlist")
def get_watchlist_details(request : Request):
    """
        Get Watchlist titles by User
    """
    user = get_user_from_db(users,request.state.user.get("email",""))
    if not user:
        raise HTTPException(status_code=404, detail="No User Found")

    watchlist = user["watchlist"]

    if not watchlist:
        return {"message": "Watchlist is empty", "shows": []}

    # Fetch all shows where show_id is in the user's watchlist
    shows = list(shows_collection.find(
        {"show_id": {"$in": watchlist}},
        {"_id": 0}  # exclude MongoDB internal _id field
    ))

    return {"count": len(shows), "shows": shows}



# --- GET user recommendations ---
@app.get("/titles/recommendation")
def get_recommendations(request: Request):
    """
    Recommend shows based on user's watchlist.
    """
    user = get_user_from_db(users, request.state.user.get("email", ""))
    if not user:
        raise HTTPException(status_code=404, detail="No User Found")

    watchlist = user.get("watchlist", [])
    if not watchlist:
        return {"message": "Watchlist is empty", "recommended_shows": []}


    titles = list(shows_collection.find(
        {"show_id": {"$in": watchlist}},
        {"_id": 0, "listed_in": 1, "cast": 1, "director": 1}
    ))

    genres_freq = {}
    for show in titles:
        for genre in show.get("listed_in", []):
            genres_freq[genre] = genres_freq.get(genre, 0) + 1
    top_genres = sorted(genres_freq.items(), key=lambda x: x[1], reverse=True)
    top_genres = [g[0] for g in top_genres[:3]] 


    cast_freq = {}
    for show in titles:
        for cast in show.get("cast", []):
            cast_freq[cast] = cast_freq.get(cast, 0) + 1
    top_cast = sorted(cast_freq.items(), key=lambda x: x[1], reverse=True)
    top_cast = [c[0] for c in top_cast[:5]] 


    director_freq = {}
    for show in titles:
        director = show["director"]
        if director:
            director_freq[director] = director_freq.get(director, 0) + 1
    top_directors = sorted(director_freq.items(), key=lambda x: x[1], reverse=True)
    top_directors = [d[0] for d in top_directors[:3]]  # top 3 directors

  
    candidates = list(shows_collection.find(
        {
            "show_id": {"$nin": watchlist},
            "$or": [
                {"listed_in": {"$in": top_genres}},
                {"cast": {"$in": top_cast}},
                {"director": {"$in": top_directors}}
            ]
        },
        {"_id": 0}
    ))


    recommendations = []
    for show in candidates:
        score = 0
        for genre in show.get("listed_in", []):
            if genre in genres_freq:
                score += genres_freq[genre]

        for cast in show.get("cast", []):
            if cast in cast_freq:
                score += cast_freq[cast]

        director = show.get("director")
        if director and director in director_freq:
                score += director_freq[director]


        show["recommendation_score"] = score
        recommendations.append(show)


    recommendations.sort(key=lambda x: x["recommendation_score"], reverse=True)

    recommendations = recommendations[:5]

    return {
        "top_genres": top_genres,
        "top_cast": top_cast,
        "top_directors": top_directors,
        "recommended_shows": recommendations
    }



# --- POST new show to watchlist ---
@app.post("/titles/watchlist")
def add_to_watchlist( show_id: str,request:Request):
    """
    Add a show to the user's watchlist.
    """
    user = get_user_from_db(users,request.state.user.get("email",""))

    if not user:
        raise HTTPException(status_code=404, detail="No User Found")


    if show_id in user["watchlist"]:
        raise HTTPException(status_code=400, detail="Show already in watchlist")

    result = users.update_one(
        {"email": user["email"]},
        {"$push": {"watchlist": show_id}}
    )

    if result.modified_count == 0:
        raise HTTPException(status_code=500, detail="Failed to update watchlist")

    return {"message": f"Show {show_id} added to {user["email"]}'s watchlist successfully"}


# --- DELETE show from watchlist ---
@app.delete("/titles/watchlist")
def delete_from_watchlist( show_id: str,request:Request):
    """
    Quickly remove a show from user's watchlist
    """

    email = request.state.user.get("email","")
    result = users.update_one(
        {"email": email},
        {"$pull": {"watchlist": show_id}}
    )

    if result.matched_count == 0:
        raise HTTPException(404, "User not found")

    return {"message": "Removed from watchlist"}


# --- GET show by search query ---
@app.get("/title/search")
def search_titles(
    q: str,
    request: Request,
    limit: int = 15,
    
):
    """
    Search shows by title or cast.
    Handles both plain strings and arrays of cast names.
    Case-insensitive partial match via regex.
    """

    age = request.state.user.get("age", 0)
    q = q.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Empty search query")

    if len(q) < 3:
        regex = {"$regex": re.escape(q), "$options": "i"}  # partial
    else:
        regex =  {"$regex": fr"\b{re.escape(q)}\b", "$options": "i"}

    query = {
        "$or": [
            {"title": regex},       # match title text
            {"cast": regex}         # match inside array of strings
        ]
    }

    if age is not None and age < 18:
        query["rating"] = {"$ne": "R"}

    results = list(shows_collection.find(query, {"_id": 0}).limit(limit))



    return {"count": len(results), "results": results}



if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
