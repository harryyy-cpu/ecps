# ECPS - Electricity Consumption Prediction System

## Run
    pip install -r requirements.txt
    python generate_data.py     # (optional) gagawa ng bagong 10,000-row dataset.csv
    python app.py               # http://127.0.0.1:5000

## Admin account (default)
    username: admin
    password: admin123
Palitan gamit environment variables: ADMIN_USERNAME, ADMIN_PASSWORD, SECRET_KEY

## Notes
- Admin lang ang nakakakita ng Users page at ng lahat ng predictions.
- Ang nag-register sa /register ay laging "User" lang.
- Kung may lumang system.db, i-delete muna para malinis (o hayaan; may auto-migration).
- Ang rates per lugar ay nasa LOCATIONS dict sa app.py. Approximate lang, i-edit ayon sa totoong bill.
