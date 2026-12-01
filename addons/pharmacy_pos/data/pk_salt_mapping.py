import re

# Built-in Pakistani & common pharmaceutical brand-to-salt reference dataset.
# Used to auto-populate generic_salt, prescription_required, and default manufacturer
# whenever online barcode indexers return a brand title without structured salt fields.
PK_BRAND_SALT_MAP = {
    "panadol extra": {"salt": "Paracetamol + Caffeine", "rx": False, "manufacturer": "GSK"},
    "panadol cf": {"salt": "Paracetamol + Pseudoephedrine + Chlorpheniramine", "rx": False, "manufacturer": "GSK"},
    "panadol": {"salt": "Paracetamol", "rx": False, "manufacturer": "GSK"},
    "calpol": {"salt": "Paracetamol", "rx": False, "manufacturer": "GSK"},
    "febrol": {"salt": "Paracetamol", "rx": False, "manufacturer": "Barrett Hodgson"},
    "disprin": {"salt": "Aspirin (Acetylsalicylic Acid)", "rx": False, "manufacturer": "Reckitt Benckiser"},
    "loprin": {"salt": "Aspirin (Low Dose)", "rx": True, "manufacturer": "Highnoon"},
    "augmentin": {"salt": "Co-Amoxiclav (Amoxicillin + Clavulanic Acid)", "rx": True, "manufacturer": "GSK"},
    "amoxil": {"salt": "Amoxicillin", "rx": True, "manufacturer": "GSK"},
    "velosef": {"salt": "Cephradine", "rx": True, "manufacturer": "GSK"},
    "brufen": {"salt": "Ibuprofen", "rx": False, "manufacturer": "Abbott"},
    "arinac": {"salt": "Ibuprofen + Pseudoephedrine", "rx": False, "manufacturer": "Abbott"},
    "flagyl": {"salt": "Metronidazole", "rx": True, "manufacturer": "Sanofi"},
    "entamizole": {"salt": "Diloxanide Furoate + Metronidazole", "rx": True, "manufacturer": "Abbott"},
    "risek": {"salt": "Omeprazole", "rx": True, "manufacturer": "Getz Pharma"},
    "omeprazole": {"salt": "Omeprazole", "rx": True, "manufacturer": False},
    "nexum": {"salt": "Esomeprazole", "rx": True, "manufacturer": "Getz Pharma"},
    "motilium": {"salt": "Domperidone", "rx": False, "manufacturer": "Martin Dow"},
    "imodium": {"salt": "Loperamide", "rx": False, "manufacturer": "Martin Dow"},
    "buscopan": {"salt": "Hyoscine Butylbromide", "rx": False, "manufacturer": "Sanofi"},
    "lorid": {"salt": "Loratadine", "rx": False, "manufacturer": "Ferozsons"},
    "softin": {"salt": "Loratadine", "rx": False, "manufacturer": "Werrick"},
    "rigix": {"salt": "Cetirizine", "rx": False, "manufacturer": "AGP"},
    "zyrtec": {"salt": "Cetirizine", "rx": False, "manufacturer": "GSK"},
    "telfast": {"salt": "Fexofenadine Hydrochloride", "rx": False, "manufacturer": "Sanofi"},
    "fexet": {"salt": "Fexofenadine Hydrochloride", "rx": False, "manufacturer": "Getz Pharma"},
    "xyzal": {"salt": "Levocetirizine", "rx": True, "manufacturer": "GSK"},
    "avil": {"salt": "Pheniramine Maleate", "rx": False, "manufacturer": "Sanofi"},
    "ponstan": {"salt": "Mefenamic Acid", "rx": False, "manufacturer": "Pfizer"},
    "voltaren": {"salt": "Diclofenac", "rx": True, "manufacturer": "Novartis"},
    "dicloran": {"salt": "Diclofenac", "rx": True, "manufacturer": "Sami"},
    "caflam": {"salt": "Diclofenac Potassium", "rx": True, "manufacturer": "Novartis"},
    "cataflam": {"salt": "Diclofenac Potassium", "rx": True, "manufacturer": "Novartis"},
    "synflex": {"salt": "Naproxen", "rx": True, "manufacturer": "Martin Dow"},
    "nuberol forte": {"salt": "Paracetamol + Orphenadrine Citrate", "rx": True, "manufacturer": "Searle"},
    "nuberol": {"salt": "Paracetamol + Orphenadrine Citrate", "rx": True, "manufacturer": "Searle"},
    "leflox": {"salt": "Levofloxacin", "rx": True, "manufacturer": "Getz Pharma"},
    "ciproxin": {"salt": "Ciprofloxacin", "rx": True, "manufacturer": "Bayer"},
    "novidat": {"salt": "Ciprofloxacin", "rx": True, "manufacturer": "Sami"},
    "azomax": {"salt": "Azithromycin", "rx": True, "manufacturer": "Sandoz"},
    "azitma": {"salt": "Azithromycin", "rx": True, "manufacturer": "Getz Pharma"},
    "klaricid": {"salt": "Clarithromycin", "rx": True, "manufacturer": "Abbott"},
    "septran": {"salt": "Co-Trimoxazole (Sulfamethoxazole + Trimethoprim)", "rx": True, "manufacturer": "GSK"},
    "ventolin": {"salt": "Salbutamol", "rx": True, "manufacturer": "GSK"},
    "singulair": {"salt": "Montelukast Sodium", "rx": True, "manufacturer": "MSD"},
    "myteka": {"salt": "Montelukast Sodium", "rx": True, "manufacturer": "Hilton"},
    "lasix": {"salt": "Furosemide", "rx": True, "manufacturer": "Sanofi"},
    "concor": {"salt": "Bisoprolol", "rx": True, "manufacturer": "Merck"},
    "norvasc": {"salt": "Amlodipine", "rx": True, "manufacturer": "Pfizer"},
    "zestril": {"salt": "Lisinopril", "rx": True, "manufacturer": "ICI"},
    "lipitor": {"salt": "Atorvastatin", "rx": True, "manufacturer": "Pfizer"},
    "atorva": {"salt": "Atorvastatin", "rx": True, "manufacturer": "Getz Pharma"},
    "glucophage": {"salt": "Metformin", "rx": True, "manufacturer": "Merck"},
    "getryl": {"salt": "Glimepiride", "rx": True, "manufacturer": "Getz Pharma"},
    "amaryl": {"salt": "Glimepiride", "rx": True, "manufacturer": "Sanofi"},
    "gravinate": {"salt": "Dimenhydrinate", "rx": False, "manufacturer": "Searle"},
    "smecta": {"salt": "Diosmectite", "rx": False, "manufacturer": "Ipsen"},
    "polyfax": {"salt": "Polymyxin B Sulfate + Bacitracin Zinc", "rx": False, "manufacturer": "GSK"},
    "tobrex": {"salt": "Tobramycin", "rx": True, "manufacturer": "Alcon"},
    "kenacomb": {"salt": "Triamcinolone + Neomycin + Nystatin + Gramicidin", "rx": True, "manufacturer": "Bristol-Myers"},
    "neurobion": {"salt": "Vitamin B1 + Vitamin B6 + Vitamin B12", "rx": False, "manufacturer": "Merck"},
    "surbex z": {"salt": "Vitamin B-Complex + Vitamin C + Zinc", "rx": False, "manufacturer": "Abbott"},
    "surbex": {"salt": "Vitamin B-Complex + Vitamin C", "rx": False, "manufacturer": "Abbott"},
    "fefol": {"salt": "Ferrous Sulfate + Folic Acid", "rx": False, "manufacturer": "GSK"},
    "cac-1000": {"salt": "Calcium Carbonate + Vitamin D3 + Vitamin C", "rx": False, "manufacturer": "Novartis"},
    "cac 1000": {"salt": "Calcium Carbonate + Vitamin D3 + Vitamin C", "rx": False, "manufacturer": "Novartis"},
    "sunny d": {"salt": "Cholecalciferol (Vitamin D3)", "rx": False, "manufacturer": "Getz Pharma"},
}

# Pre-sort longest brand names first so multi-word brands match before base brands.
_SORTED_BRANDS = sorted(PK_BRAND_SALT_MAP.keys(), key=len, reverse=True)


def match_pk_brand(text):
    """Return matching PK brand metadata dict if any known brand appears in text."""
    if not text:
        return None
    lowered = text.lower()
    for brand in _SORTED_BRANDS:
        if re.search(rf"(?<![a-z0-9]){re.escape(brand)}(?![a-z0-9])", lowered):
            return {"brand_key": brand, **PK_BRAND_SALT_MAP[brand]}
    return None
