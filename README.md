## 🧩 Installation Guide

### 1️⃣ Create and activate a virtual environment

```bash
# Create a new virtual environment
python -m venv .venv

# Activate it
& .venv/Scripts/Activate.ps1    # ← Windows (PowerShell)
# . .venv/bin/activate           # ← Linux / macOS
```

---

### 2️⃣ Install the DIGIdat Database Interface

```bash
# Install directly from the Github repository
pip 
```

---

### 3️⃣ Download and configure the DIGIdat database

```bash
# Download the main DIGIdat database and create a local config file
digidat-db-install --url ""
```

After this step, the files will be stored automatically in the **user-specific data directories**:

| File Type | Windows | Linux | macOS |
|------------|----------|--------|--------|
| **Database** | `C:\Users\<USERNAME>\AppData\Local\digidat_db_interface\db\DIGIdat_MetadataAndMeasurements.db` | `/home/<username>/.local/share/digidat_db_interface/db/DIGIdat_MetadataAndMeasurements.db` | `/Users/<username>/Library/Application Support/digidat_db_interface/db/DIGIdat_MetadataAndMeasurements.db` |
| **Config file** | `C:\Users\<USERNAME>\AppData\Local\digidat_db_interface\config\config.toml` | `/home/<username>/.config/digidat_db_interface/config.toml` | `/Users/<username>/Library/Preferences/digidat_db_interface/config.toml` |

_(Paths follow the [platformdirs](https://pypi.org/project/platformdirs/) conventions used in the library.)_

---

### 4️⃣ Verify installation

```bash
# Print version and description to confirm successful setup
python -c "import digidat_db_interface as dd; dd.describe()"
```
