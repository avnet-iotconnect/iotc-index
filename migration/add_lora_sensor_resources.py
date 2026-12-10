"""One-time: expand docs/lora-sensors-avnet-newark.csv (iotc-lora-demos) into
per-product `sensor`-kind rows in data/resources.csv, attached to the LoRaWAN
sensor family pseudo-boards. Titles carry part number + model + measures + band
so the site search box (which indexes board resource titles) finds every product.

Usage: python migration/add_lora_sensor_resources.py <lora-sensors.csv> data/resources.csv
"""
import csv, io, sys

SRC, DST = sys.argv[1], sys.argv[2]

FAMILY = {
    "TE Connectivity": "TE-LORA-SENSORS",
    "MultiTech": "MULTITECH-RBS",
    "Advantech": "ADVANTECH-LORA-SENSORS",
    "Ezurio (Laird Connectivity)": "EZURIO-RS1XX",
    "Seeed Studio": "SEEED-SENSECAP",
}
OTHER = "OTHER-LORA-SENSORS"
SHORT = {
    "The Things Network": "TTN", "Yokogawa": "Yokogawa", "Honeywell": "Honeywell",
    "Carlo Gavazzi": "Carlo Gavazzi", "Pepperl+Fuchs": "Pepperl+Fuchs",
    "Vantron": "Vantron", "Semtech": "Semtech", "STMicroelectronics": "ST",
}

def flag(notes, model):
    t = (notes + " " + model).lower()
    if "nrnd" in t: return " [NRND]"
    if "discontinued" in t or "no longer" in t: return " [discontinued]"
    if "legacy" in t or "obsolete" in t: return " [legacy]"
    if "not lorawan" in t: return " [private LoRa, not LoRaWAN]"
    return ""

rows, counts = [], {}
for r in csv.DictReader(open(SRC, encoding="utf-8-sig")):
    sup = r["Supplier"].strip()
    pn, model = r["Part Number"].strip(), r["Model / Family"].strip()
    meas, band = r["Measures"].strip(), r["Band"].strip()
    url = r["Avnet URL"].strip() or r["Newark URL"].strip() or r["Supplier URL"].strip()
    if sup == "STMicroelectronics" and pn == "STEVAL-ASTRA1B":
        continue  # already a standalone board in the catalog
    fam = FAMILY.get(sup, OTHER)
    f = flag(r.get("Notes", ""), model)
    if fam == "TE-LORA-SENSORS" or fam == "SEEED-SENSECAP":
        title = f"{model} ({pn}) — {meas}, {band}{f}"
    elif fam == OTHER:
        title = f"{SHORT[sup]} {model} ({pn}) — {meas}, {band}{f}"
    else:
        title = f"{pn} — {meas} ({model}, {band}){f}"
    rows.append([fam, "board", "sensor", title, url])
    counts[fam] = counts.get(fam, 0) + 1

assert all(r[4] for r in rows), "every row needs a URL"
buf = io.StringIO()
w = csv.writer(buf, quoting=csv.QUOTE_MINIMAL, lineterminator="\n")
for r in rows: w.writerow(r)
with open(DST, "a", encoding="utf-8", newline="") as fh:
    fh.write(buf.getvalue())
print(counts, "total:", sum(counts.values()))
