from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn
import json
import math
import random
from typing import List, Dict

app = FastAPI()

# Allow your frontend (adjust origins in prod)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve static frontend if you want: uvicorn main:app --reload and open /static
app.mount("/static", StaticFiles(directory="../frontend", html=True), name="static")

# ---- Game data ----

with open("locations.json", "r", encoding="utf-8") as f:
    LOCATIONS = json.load(f)

class Guess(BaseModel):
    username: str
    lat: float
    lng: float

class PlayerState(BaseModel):
    username: str
    score: int = 0

class RoomState:
    def __init__(self):
        self.current_location = random.choice(LOCATIONS)
        self.players: Dict[str, PlayerState] = {}
        self.guesses: Dict[str, Dict] = {}  # username -> {lat, lng, distance, points}

    def new_round(self):
        self.current_location = random.choice(LOCATIONS)
        self.guesses = {}

room_state = RoomState()
clients: Dict[str, WebSocket] = {}  # username -> websocket

# ---- Utility functions ----

def haversine_distance(lat1, lon1, lat2, lon2):
    # Distance in km between two lat/lon points on Earth
    R = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def calc_points(distance_km):
    # simple scoring: 0–5000 pts, exponential decay by distance
    # close (<10km) ~ near max, far (>2000km) ~ near 0
    max_points = 5000
    return int(max_points * math.exp(-distance_km / 400))

async def broadcast(message: dict):
    dead = []
    for username, ws in clients.items():
        try:
            await ws.send_json(message)
        except Exception:
            dead.append(username)
    for u in dead:
        if u in clients:
            del clients[u]

# ---- WebSocket endpoint ----

@app.websocket("/ws/{username}")
async def websocket_endpoint(websocket: WebSocket, username: str):
    await websocket.accept()

    # register client
    clients[username] = websocket
    if username not in room_state.players:
        room_state.players[username] = PlayerState(username=username, score=0)

    # send initial state to this user
    await websocket.send_json({
        "type": "init",
        "payload": {
            "username": username,
            "location": {
                "lat": room_state.current_location["lat"],
                "lng": room_state.current_location["lng"],
                "name": room_state.current_location["name"],  # hide on frontend
            },
            "players": [p.dict() for p in room_state.players.values()]
        }
    })

    # notify others that a new player joined
    await broadcast({
        "type": "player_joined",
        "payload": {
            "username": username,
            "players": [p.dict() for p in room_state.players.values()]
        }
    })

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "guess":
                guess = Guess(**data["payload"])
                # compute distance/points
                true_lat = room_state.current_location["lat"]
                true_lng = room_state.current_location["lng"]
                d = haversine_distance(guess.lat, guess.lng, true_lat, true_lng)
                pts = calc_points(d)

                room_state.guesses[guess.username] = {
                    "lat": guess.lat,
                    "lng": guess.lng,
                    "distance_km": round(d, 1),
                    "points": pts,
                }

                # update score
                room_state.players[guess.username].score += pts

                # If all connected players have guessed, end round
                if set(room_state.guesses.keys()) == set(clients.keys()):
                    results = []
                    for u, g in room_state.guesses.items():
                        results.append({
                            "username": u,
                            "distance_km": g["distance_km"],
                            "points": g["points"],
                            "total_score": room_state.players[u].score
                        })

                    await broadcast({
                        "type": "round_result",
                        "payload": {
                            "true_location": room_state.current_location,
                            "results": results
                        }
                    })

                    # start new round
                    room_state.new_round()
                    await broadcast({
                        "type": "new_round",
                        "payload": {
                            "location": {
                                "lat": room_state.current_location["lat"],
                                "lng": room_state.current_location["lng"],
                                "name": room_state.current_location["name"],
                            },
                            "players": [p.dict() for p in room_state.players.values()]
                        }
                    })

            # you can add more message types (e.g. chat) here

    except WebSocketDisconnect:
        # cleanup
        if username in clients:
            del clients[username]
        await broadcast({
            "type": "player_left",
            "payload": {
                "username": username,
                "players": [p.dict() for p in room_state.players.values() if p.username in clients]
            }
        })

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
