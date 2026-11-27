"""Run the money calendar on its own, without the TrustRoom chat backend.

    BANKING_API_URL=http://localhost:8000/api uvicorn forecast_dev:app --port 3002 --reload
    open http://localhost:3002/forecast-demo
"""

from fastapi import FastAPI

import forecast

app = FastAPI(title="Money calendar (dev)")
app.include_router(forecast.router)
