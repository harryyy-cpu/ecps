# ECPS - Electricity Consumption Prediction System

## Run
    pip install -r requirements.txt
    python generate_data.py     # (optional) creates a new 10,000-row dataset.csv
    python app.py               # http://127.0.0.1:5000

## Default admin account
    username: admin
    password: admin123
Change it with the environment variables ADMIN_USERNAME, ADMIN_PASSWORD and SECRET_KEY.

## Notes
- Only the admin can open the Users page and see all predictions.
- Anyone who registers at /register always gets the "User" role.
- Charts are interactive (Chart.js, bundled in static/chart.umd.js, so no internet is needed).
- If you have an old system.db, delete it for a clean start (an auto-migration also handles it).
- Electricity rates per location live in the LOCATIONS dict in app.py. They are approximate, so edit them to match real bills.
