import csv
import random

random.seed(42)

ROWS = 10000          # dati 2,000 — ngayon 10,000 na
FILENAME = "dataset.csv"

with open(FILENAME, mode="w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(["temp", "occupants", "appliances", "kwh"])

    for _ in range(ROWS):
        temp = round(random.uniform(24.0, 38.0), 1)
        occupants = random.randint(1, 10)
        appliances = random.randint(3, 25)

        # base usage + realistic noise (gaussian, hindi na masyadong "perfect")
        noise = random.gauss(0, 35)
        kwh = (temp * 11.5) + (occupants * 28.0) + (appliances * 18.5) - 180 + noise
        kwh = max(50.0, round(kwh, 2))

        writer.writerow([temp, occupants, appliances, kwh])

print(f"Success! Naka-save na ang {ROWS:,} rows sa {FILENAME}")
