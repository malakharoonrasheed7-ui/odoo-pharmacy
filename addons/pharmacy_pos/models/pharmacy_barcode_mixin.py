import calendar
import datetime
import logging
import re

from lxml import html as lxml_html
import requests

from odoo import _, api, fields, models

from ..data.pk_salt_mapping import match_pk_brand

_logger = logging.getLogger(__name__)

FNC1 = "\x1d"

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 OdooPharmacyPOS/20.0"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

FORM_KEYWORD_MAP = [
    ("tablet", "tablet"),
    ("tablets", "tablet"),
    ("tab", "tablet"),
    ("tabs", "tablet"),
    ("caplet", "tablet"),
    ("capsule", "capsule"),
    ("capsules", "capsule"),
    ("cap", "capsule"),
    ("caps", "capsule"),
    ("syrup", "syrup"),
    ("suspension", "syrup"),
    ("susp", "syrup"),
    ("solution", "syrup"),
    ("elixir", "syrup"),
    ("oral liquid", "syrup"),
    ("syp", "syrup"),
    ("injection", "injection"),
    ("injectable", "injection"),
    ("inj", "injection"),
    ("ampoule", "injection"),
    ("vial", "injection"),
    ("infusion", "injection"),
    ("drops", "drops"),
    ("drop", "drops"),
    ("eye drop", "drops"),
    ("ear drop", "drops"),
    ("ophthalmic", "drops"),
    ("otic", "drops"),
    ("ointment", "ointment"),
    ("cream", "ointment"),
    ("gel", "ointment"),
    ("lotion", "ointment"),
    ("inhaler", "inhaler"),
    ("aerosol", "inhaler"),
    ("rotacaps", "inhaler"),
    ("spray", "inhaler"),
]

STRENGTH_RE = re.compile(
    r"(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)?\s*(?:mg|ml|mcg|ug|gm|g|iu|%)\b)",
    re.IGNORECASE,
)

PACK_SIZE_RE = re.compile(
    r"\b(\d+\s*[xX*]\s*\d+|\d+\s*'?\s*s|\d+\s*(?:tablets?|tabs?|capsules?|caps?|vials?|ampoules?|sachets?|strips?|bottles?|ml|l))\b",
    re.IGNORECASE,
)


class PharmacyBarcodeMixin(models.AbstractModel):
    """Shared barcode/GS1 DataMatrix parser, text extractor, and multi-source lookup."""

    _name = "pharmacy.barcode.mixin"
    _description = "Pharmacy Barcode & GS1 Lookup Mixin"

    @api.model
    def _gs1_yymmdd_to_date(self, yymmdd):
        """Convert GS1 YYMMDD string (supporting day '00' -> month end) to date."""
        if not yymmdd or not re.fullmatch(r"\d{6}", yymmdd):
            return False
        yy = int(yymmdd[0:2])
        mm = int(yymmdd[2:4])
        dd = int(yymmdd[4:6])
        if not (1 <= mm <= 12):
            return False
        today = fields.Date.context_today(self)
        current_century = today.year // 100
        diff = yy - (today.year % 100)
        if 51 <= diff <= 99:
            century = current_century - 1
        elif -99 <= diff <= -50:
            century = current_century + 1
        else:
            century = current_century
        year = century * 100 + yy
        if dd == 0:
            dd = calendar.monthrange(year, mm)[1]
        try:
            return datetime.date(year, mm, dd)
        except ValueError:
            return False

    @api.model
    def _parse_pk_gs1_ai240(self, payload):
        """Decode Pakistani DRAP GS1 AI (240) payload (e.g., 'loridtab1*10Rs40.00')."""
        if not payload or not isinstance(payload, str):
            return {}

        work = payload.strip()

        # 1. Extract price (Rs40.00 / RS 40 / PKR 40.00)
        list_price = 0.0
        price_match = re.search(r"(?:Rs\.?|PKR)\s*(\d+(?:\.\d{1,2})?)", work, re.IGNORECASE)
        if price_match:
            list_price = float(price_match.group(1))
            work = (work[: price_match.start()] + " " + work[price_match.end() :]).strip()

        # 2. Extract pack size (1*10, 2*10, 1x10, 10s, 60ml, 120ml)
        pack_size = False
        pack_match = re.search(
            r"(\d+\s*[*xX]\s*\d+|\d+\s*'?\s*s|\d+\s*(?:ml|l))\s*$",
            work,
            re.IGNORECASE,
        )
        if not pack_match:
            pack_match = re.search(
                r"(\d+\s*[*xX]\s*\d+|\d+\s*'?\s*s|\d+\s*(?:ml|l))",
                work,
                re.IGNORECASE,
            )
        if pack_match:
            pack_size = re.sub(r"\s+", "", pack_match.group(1))
            work = (work[: pack_match.start()] + " " + work[pack_match.end() :]).strip()

        # 3. Detect concatenated/suffixed dosage form right before pack size
        medicine_form = False
        ai240_forms = [
            ("tablets", "tablet"),
            ("tablet", "tablet"),
            ("tabs", "tablet"),
            ("tab", "tablet"),
            ("capsules", "capsule"),
            ("capsule", "capsule"),
            ("caps", "capsule"),
            ("cap", "capsule"),
            ("syrup", "syrup"),
            ("susp", "syrup"),
            ("syp", "syrup"),
            ("injection", "injection"),
            ("inj", "injection"),
            ("drops", "drops"),
            ("drop", "drops"),
            ("drp", "drops"),
            ("ointment", "ointment"),
            ("oint", "ointment"),
            ("cream", "ointment"),
            ("crm", "ointment"),
            ("gel", "ointment"),
            ("inhaler", "inhaler"),
            ("inh", "inhaler"),
        ]
        for suffix, mapped_form in ai240_forms:
            m_form = re.search(rf"{re.escape(suffix)}$", work, re.IGNORECASE)
            if m_form and m_form.start() >= 2:
                medicine_form = mapped_form
                work = work[: m_form.start()].strip()
                break

        # 4. Extract strength if embedded (e.g., augmentin625mg -> 625mg)
        strength = False
        m_strength = STRENGTH_RE.search(work)
        if m_strength:
            strength = re.sub(r"\s+", "", m_strength.group(1))
            brand_part = (work[: m_strength.start()] + " " + work[m_strength.end() :]).strip()
            brand_clean = re.sub(r"[\s_\-]+", " ", brand_part).strip().title()
            name = f"{brand_clean} {strength}".strip() if brand_clean else strength
        else:
            brand_clean = re.sub(r"[\s_\-]+", " ", work).strip().title()
            name = brand_clean

        # 5. Match against PK brand-to-salt reference map
        pk_match = match_pk_brand(brand_clean or payload)
        return {
            "name": name or False,
            "strength": strength,
            "medicine_form": medicine_form,
            "pack_size": pack_size,
            "list_price": list_price,
            "generic_salt": pk_match["salt"] if pk_match else False,
            "prescription_required": bool(pk_match["rx"]) if pk_match else False,
            "manufacturer_name": pk_match.get("manufacturer") if pk_match else False,
            "pk_salt_matched": bool(pk_match),
        }

    @api.model
    def _parse_gs1_barcode(self, raw_scan):
        """Parse 2D GS1 DataMatrix string including AI (01), (17), (10), (21), and (240)."""
        cleaned = raw_scan.strip()
        cleaned = re.sub(r"^\](?:d2|C1|Q3|E0)", "", cleaned)
        cleaned = cleaned.replace("<GS>", FNC1).replace("\\x1d", FNC1)

        ais = {}
        if "(" in cleaned and ")" in cleaned and re.search(r"\((?:01|10|17|21|240)\)", cleaned):
            for ai, val in re.findall(r"\((\d{2,4})\)([^(]+)", cleaned):
                ais[ai] = val.strip().rstrip(FNC1)
            return ais

        if not (cleaned.startswith("01") and len(cleaned) >= 16 and cleaned[2:16].isdigit()):
            return ais

        pos = 0
        length = len(cleaned)
        while pos < length:
            if cleaned[pos] in (FNC1, "#"):
                pos += 1
                continue
            if cleaned.startswith("01", pos) and pos + 16 <= length and cleaned[pos + 2 : pos + 16].isdigit():
                ais["01"] = cleaned[pos + 2 : pos + 16]
                pos += 16
            elif (
                cleaned.startswith(("17", "11", "13", "15"), pos)
                and pos + 8 <= length
                and cleaned[pos + 2 : pos + 8].isdigit()
            ):
                ai = cleaned[pos : pos + 2]
                ais[ai] = cleaned[pos + 2 : pos + 8]
                pos += 8
            elif cleaned.startswith("240", pos):
                pos += 3
                end = length
                for sep in (FNC1, "#"):
                    idx = cleaned.find(sep, pos)
                    if idx != -1 and idx < end:
                        end = idx
                ais["240"] = cleaned[pos:end].strip()
                pos = end + 1 if end < length else length
            elif cleaned.startswith(("10", "21"), pos):
                ai = cleaned[pos : pos + 2]
                pos += 2
                end = length
                for sep in (FNC1, "#"):
                    idx = cleaned.find(sep, pos)
                    if idx != -1 and idx < end:
                        end = idx
                segment = cleaned[pos:end]
                # Handle USB HID scanners that omit FNC1 before trailing (17)YYMMDD or (240)<brand>
                if "17" not in ais:
                    m_exp = re.search(
                        r"17\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])(?=$|240|21|11|13|15)",
                        segment,
                    )
                    if m_exp:
                        end = pos + m_exp.start()
                        segment = cleaned[pos:end]
                m_240 = re.search(r"240(?=[A-Za-z])", segment)
                if m_240:
                    end = pos + m_240.start()
                    segment = cleaned[pos:end]
                # Handle USB HID scanners that drop FNC1 between (10) Batch and (21) randomized Serial
                if ai == "10" and "21" not in ais and end == length:
                    m_ser = re.match(r"^([A-Za-z]{1,5}[-/]?\d{2,6})21([A-Z0-9]{8,20})$", segment)
                    if m_ser:
                        segment = m_ser.group(1)
                        end = pos + len(segment)
                ais[ai] = segment.strip()
                pos = end + 1 if (end < length and cleaned[end] in (FNC1, "#")) else end
            else:
                break
        return ais

    @api.model
    def _parse_pharmacy_barcode(self, raw_scan):
        """Parse 1D retail barcode or 2D GS1 DataMatrix string into structured dict."""
        if not raw_scan or not isinstance(raw_scan, str):
            return {}

        cleaned = raw_scan.strip()
        cleaned = re.sub(r"^\](?:d2|C1|Q3|E0)", "", cleaned)
        cleaned = cleaned.replace("<GS>", FNC1).replace("\\x1d", FNC1)

        result = {
            "raw": raw_scan.strip(),
            "is_gs1": False,
            "gtin": False,
            "barcode": False,
            "barcode_candidates": [],
            "lot_name": False,
            "expiration_date": False,
            "serial_number": False,
            "ai_240": False,
            "pk_gs1_data": {},
        }

        ais = self._parse_gs1_barcode(raw_scan)

        if "01" in ais:
            gtin = ais["01"]
            result["is_gs1"] = True
            result["gtin"] = gtin
            canonical = gtin[1:] if len(gtin) == 14 and gtin.startswith("0") else gtin
            result["barcode"] = canonical
            candidates = [gtin, canonical]
            if len(gtin) == 14 and gtin.startswith("00"):
                candidates.append(gtin[2:])
            stripped = gtin.lstrip("0")
            if stripped:
                candidates.append(stripped)
            result["barcode_candidates"] = list(dict.fromkeys(candidates))

            if "17" in ais:
                result["expiration_date"] = self._gs1_yymmdd_to_date(ais["17"])
            if "10" in ais:
                result["lot_name"] = ais["10"]
            if "21" in ais:
                result["serial_number"] = ais["21"]
            if "240" in ais:
                result["ai_240"] = ais["240"]
                result["pk_gs1_data"] = self._parse_pk_gs1_ai240(ais["240"])
        else:
            code = cleaned.replace(FNC1, "").strip()
            result["barcode"] = code
            candidates = [code]
            if code.isdigit():
                if len(code) == 12:
                    candidates.extend(["0" + code, "00" + code])
                elif len(code) == 13:
                    candidates.append("0" + code)
                elif len(code) == 14 and code.startswith("0"):
                    candidates.append(code[1:])
                stripped = code.lstrip("0")
                if stripped:
                    candidates.append(stripped)
            result["barcode_candidates"] = list(dict.fromkeys(candidates))

        return result

    @api.model
    def _find_existing_medicine(self, barcode_candidates, exclude_tmpl_id=False):
        """Return matching product.template if any barcode candidate already exists."""
        if not barcode_candidates:
            return self.env["product.template"]
        domain = [("barcode", "in", barcode_candidates)]
        if exclude_tmpl_id:
            domain.append(("product_tmpl_id", "!=", exclude_tmpl_id))
        variant = self.env["product.product"].search(domain, limit=1)
        if variant:
            return variant.product_tmpl_id
        tmpl_domain = [("barcode", "in", barcode_candidates)]
        if exclude_tmpl_id:
            tmpl_domain.append(("id", "!=", exclude_tmpl_id))
        return self.env["product.template"].search(tmpl_domain, limit=1)

    @api.model
    def _map_dosage_form(self, raw_form):
        """Map free-text dosage form from raw title or API to medicine_form selection."""
        if not raw_form:
            return False
        lower = raw_form.lower()
        for keyword, mapped in FORM_KEYWORD_MAP:
            if re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", lower):
                return mapped
        return "other"

    @api.model
    def _parse_medicine_string(self, raw_title):
        """Parse raw pharmaceutical product title into structured fields & PK salt match."""
        if not raw_title or not isinstance(raw_title, str):
            return {}

        title = re.sub(r"\s+", " ", raw_title).strip()
        # Extract trailing " - Manufacturer" if present
        trailing_mfr = False
        if " - " in title:
            parts = title.rsplit(" - ", 1)
            if len(parts[1].strip()) <= 40:
                title, trailing_mfr = parts[0].strip(), parts[1].strip()

        # 1. Strength extraction
        strength = False
        strength_match = STRENGTH_RE.search(title)
        if strength_match:
            strength = re.sub(r"\s+", "", strength_match.group(1))

        # 2. Dosage form detection
        medicine_form = False
        lower_title = title.lower()
        for keyword, mapped in FORM_KEYWORD_MAP:
            if re.search(rf"(?<![a-z]){re.escape(keyword)}(?![a-z])", lower_title):
                medicine_form = mapped
                break

        # 3. Pack size extraction (avoid capturing strength if ml is liquid bottle vs pack)
        pack_size = False
        for m in PACK_SIZE_RE.finditer(title):
            token = m.group(1).strip()
            if strength and token.lower().replace(" ", "") == strength.lower():
                continue
            pack_size = re.sub(r"\s+", " ", token)
            break

        # 4. Clean brand name (keep brand + strength, strip pack count & dosage form suffixes)
        clean_name = title
        if pack_size:
            clean_name = re.sub(re.escape(pack_size), "", clean_name, flags=re.IGNORECASE)
        for keyword, _mapped in FORM_KEYWORD_MAP:
            clean_name = re.sub(
                rf"(?<![a-z]){re.escape(keyword)}(?![a-z])",
                "",
                clean_name,
                flags=re.IGNORECASE,
            )
        clean_name = re.sub(r"\b(?:by|from|pack|strip|box)\b", "", clean_name, flags=re.IGNORECASE)
        clean_name = re.sub(r"[\s,|/\-]+$", "", re.sub(r"\s+", " ", clean_name)).strip()
        if not clean_name:
            clean_name = title

        # 5. Pakistani Brand-to-Salt Dictionary matching
        pk_match = match_pk_brand(raw_title)
        generic_salt = pk_match["salt"] if pk_match else False
        rx_flag = bool(pk_match["rx"]) if pk_match else False
        manufacturer_name = trailing_mfr or (pk_match.get("manufacturer") if pk_match else False)

        return {
            "name": clean_name,
            "strength": strength,
            "medicine_form": medicine_form,
            "pack_size": pack_size,
            "generic_salt": generic_salt,
            "prescription_required": rx_flag,
            "manufacturer_name": manufacturer_name,
            "pk_salt_matched": bool(pk_match),
        }

    @api.model
    def _extract_ndc_candidates(self, barcode_candidates):
        """Derive possible US FDA NDC formats from 12/13/14-digit pharma barcodes."""
        ndcs = []
        for code in barcode_candidates:
            digits = re.sub(r"\D", "", code or "")
            core10 = None
            if len(digits) == 14 and digits.startswith("003"):
                core10 = digits[3:13]
            elif len(digits) == 13 and digits.startswith("03"):
                core10 = digits[2:12]
            elif len(digits) == 12 and digits.startswith("3"):
                core10 = digits[1:11]
            elif len(digits) in (10, 11):
                core10 = digits[-10:]
            if core10 and len(core10) == 10:
                ndcs.extend([
                    f"{core10[:4]}-{core10[4:8]}-{core10[8:]}",
                    f"{core10[:5]}-{core10[5:8]}-{core10[8:]}",
                    f"{core10[:5]}-{core10[5:9]}-{core10[9:]}",
                    f"{core10[:4]}-{core10[4:8]}",
                    f"{core10[:5]}-{core10[5:8]}",
                    f"{core10[:5]}-{core10[5:9]}",
                ])
        return list(dict.fromkeys(ndcs))

    @api.model
    def _build_result_from_title(self, raw_title, source, extra=None):
        """Enrich any online raw title using _parse_medicine_string and PK salt mapping."""
        parsed = self._parse_medicine_string(raw_title)
        extra = extra or {}
        source_label = source
        if parsed.get("pk_salt_matched"):
            source_label = f"{source} + PK Salt Dictionary ({parsed['generic_salt']})"
        return {
            "found": True,
            "source": source_label,
            "raw_title": raw_title,
            "name": parsed.get("name") or raw_title,
            "generic_salt": extra.get("generic_salt") or parsed.get("generic_salt") or False,
            "strength": extra.get("strength") or parsed.get("strength") or False,
            "medicine_form": extra.get("medicine_form") or parsed.get("medicine_form") or False,
            "pack_size": extra.get("pack_size") or parsed.get("pack_size") or False,
            "manufacturer_name": extra.get("manufacturer_name") or parsed.get("manufacturer_name") or False,
            "prescription_required": extra.get("prescription_required") or parsed.get("prescription_required") or False,
        }

    @api.model
    def _lookup_openfoodfacts(self, barcode_candidates, timeout=4):
        """Query Open Food Facts / Open Products Facts v2 API."""
        for code in barcode_candidates[:2]:
            if not (code and code.isdigit() and 8 <= len(code) <= 14):
                continue
            try:
                resp = requests.get(
                    f"https://world.openfoodfacts.org/api/v2/product/{code}.json",
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                if resp.status_code != 200:
                    continue
                data = resp.json()
                if data.get("status") != 1:
                    continue
                prod = data.get("product") or {}
                title = prod.get("product_name") or prod.get("product_name_en") or prod.get("generic_name")
                if not title:
                    continue
                return self._build_result_from_title(
                    title,
                    "OpenFoodFacts GTIN API",
                    extra={
                        "generic_salt": prod.get("generic_name") or False,
                        "pack_size": prod.get("quantity") or False,
                        "manufacturer_name": prod.get("brands") or False,
                    },
                )
            except Exception as err:
                _logger.debug("OpenFoodFacts lookup failed for %s: %s", code, err)
        return {"found": False}

    @api.model
    def _lookup_upcitemdb(self, barcode_candidates, timeout=4):
        """Query UPCitemdb trial lookup endpoint."""
        for code in barcode_candidates[:2]:
            if not (code and code.isdigit() and 8 <= len(code) <= 14):
                continue
            try:
                resp = requests.get(
                    "https://api.upcitemdb.com/prod/trial/lookup",
                    params={"upc": code},
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                if resp.status_code != 200:
                    continue
                items = resp.json().get("items") or []
                if not items:
                    continue
                item = items[0]
                title = item.get("title")
                if not title:
                    continue
                return self._build_result_from_title(
                    title,
                    "UPCitemdb Global GTIN API",
                    extra={
                        "pack_size": item.get("size") or False,
                        "manufacturer_name": item.get("brand") or False,
                    },
                )
            except Exception as err:
                _logger.debug("UPCitemdb lookup failed for %s: %s", code, err)
        return {"found": False}

    @api.model
    def _lookup_openfda_and_rxnorm(self, barcode_candidates, timeout=4):
        """Query OpenFDA Drug NDC API and NLM RxNorm REST API."""
        queries = []
        for code in barcode_candidates[:3]:
            if code and code.isdigit():
                queries.append(f'openfda.upc:"{code}"')
        for ndc in self._extract_ndc_candidates(barcode_candidates)[:4]:
            if ndc.count("-") == 2:
                queries.append(f'packaging.package_ndc:"{ndc}"')
            else:
                queries.append(f'product_ndc:"{ndc}"')

        for query in queries:
            try:
                resp = requests.get(
                    "https://api.fda.gov/drug/ndc.json",
                    params={"search": query, "limit": 1},
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                if resp.status_code != 200:
                    continue
                results = resp.json().get("results") or []
                if not results:
                    continue
                item = results[0]
                active_ings = item.get("active_ingredients") or []
                generic = item.get("generic_name") or ", ".join(
                    ing.get("name", "") for ing in active_ings if ing.get("name")
                )
                strength = ", ".join(
                    ing.get("strength", "") for ing in active_ings if ing.get("strength")
                )
                packaging = item.get("packaging") or []
                pack_desc = packaging[0].get("description") if packaging else False
                prod_type = (item.get("product_type") or "").upper()
                raw_title = item.get("brand_name") or generic
                if raw_title:
                    return self._build_result_from_title(
                        raw_title,
                        "OpenFDA Drug NDC API",
                        extra={
                            "generic_salt": generic or False,
                            "strength": strength or False,
                            "medicine_form": self._map_dosage_form(item.get("dosage_form")),
                            "pack_size": pack_desc or False,
                            "manufacturer_name": item.get("labeler_name") or False,
                            "prescription_required": "PRESCRIPTION" in prod_type,
                        },
                    )
            except Exception as err:
                _logger.debug("OpenFDA lookup failed for %s: %s", query, err)

        for ndc in self._extract_ndc_candidates(barcode_candidates)[:3]:
            try:
                rxcui_resp = requests.get(
                    "https://rxnav.nlm.nih.gov/REST/rxcui.json",
                    params={"idtype": "NDC", "id": ndc},
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                rxcui = False
                if rxcui_resp.status_code == 200:
                    ids = (rxcui_resp.json().get("idGroup") or {}).get("rxnormId") or []
                    rxcui = ids[0] if ids else False
                if rxcui:
                    prop_resp = requests.get(
                        f"https://rxnav.nlm.nih.gov/REST/rxcui/{rxcui}/properties.json",
                        headers=HTTP_HEADERS,
                        timeout=timeout,
                    )
                    if prop_resp.status_code == 200:
                        props = prop_resp.json().get("properties") or {}
                        concept_name = props.get("name") or props.get("synonym")
                        if concept_name:
                            return self._build_result_from_title(
                                concept_name,
                                "NLM RxNorm API",
                                extra={"generic_salt": concept_name},
                            )
            except Exception as err:
                _logger.debug("RxNorm lookup failed for %s: %s", ndc, err)
        return {"found": False}

    @api.model
    def _lookup_online_barcode_indexers(self, barcode_candidates, timeout=4):
        """Lightweight HTTP fallback on public barcode indexers for regional GS1 codes (e.g., 896...)."""
        for code in barcode_candidates[:2]:
            if not (code and code.isdigit() and 8 <= len(code) <= 14):
                continue

            # 1. BarcodeLookup public product page
            try:
                resp = requests.get(
                    f"https://www.barcodelookup.com/{code}",
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                if resp.status_code == 200 and resp.text:
                    lower_body = resp.text.lower()
                    if "captcha" not in lower_body and "just a moment" not in lower_body:
                        doc = lxml_html.fromstring(resp.text)
                        headings = doc.xpath("//h4/text() | //h1/text()")
                        for h in headings:
                            text = re.sub(r"\s+", " ", h or "").strip()
                            if (
                                text
                                and code not in text
                                and "barcode lookup" not in text.lower()
                                and len(text) >= 3
                            ):
                                return self._build_result_from_title(text, "BarcodeLookup Web Index")
            except Exception as err:
                _logger.debug("BarcodeLookup fallback failed for %s: %s", code, err)

            # 2. DuckDuckGo HTML lightweight query for exact barcode string
            try:
                resp = requests.get(
                    "https://html.duckduckgo.com/html/",
                    params={"q": f'"{code}"'},
                    headers=HTTP_HEADERS,
                    timeout=timeout,
                )
                if resp.status_code == 200 and resp.text:
                    lower_body = resp.text.lower()
                    if "captcha" not in lower_body and "anomaly" not in lower_body:
                        doc = lxml_html.fromstring(resp.text)
                        titles = doc.xpath("//a[contains(@class, 'result__a')]//text()")
                        for raw_t in titles:
                            cleaned = re.sub(r"\s+", " ", raw_t or "").strip()
                            cleaned = re.sub(rf"\b{re.escape(code)}\b", "", cleaned).strip(" -|:")
                            if len(cleaned) >= 4 and "duckduckgo" not in cleaned.lower():
                                return self._build_result_from_title(cleaned, "Web Barcode Search Index")
            except Exception as err:
                _logger.debug("DuckDuckGo HTML fallback failed for %s: %s", code, err)
        return {"found": False}

    @api.model
    def _lookup_medicine_metadata(self, barcode_or_candidates):
        """Query multi-source online APIs sequentially with 4s timeouts and offline fallback."""
        if isinstance(barcode_or_candidates, str):
            raw = barcode_or_candidates.strip()
            parsed = self._parse_pharmacy_barcode(raw)
            barcode_candidates = parsed.get("barcode_candidates") or ([raw] if raw else [])
        else:
            barcode_candidates = [c for c in (barcode_or_candidates or []) if c]

        for fetcher in (
            self._lookup_openfoodfacts,
            self._lookup_upcitemdb,
            self._lookup_openfda_and_rxnorm,
            self._lookup_online_barcode_indexers,
        ):
            res = fetcher(barcode_candidates)
            if res.get("found"):
                return res

        return {
            "found": False,
            "source": _(
                "Not in public online DB — enter Brand Name below (PK Salt auto-fills)."
            ),
        }

    @api.model
    def _resolve_manufacturer_partner(self, manufacturer_name):
        """Find or create a res.partner record for a matched drug manufacturer."""
        if not manufacturer_name:
            return self.env["res.partner"]
        Partner = self.env["res.partner"]
        partner = Partner.search([("name", "=ilike", manufacturer_name.strip())], limit=1)
        if not partner:
            partner = Partner.create({
                "name": manufacturer_name.strip(),
                "is_company": True,
                "supplier_rank": 1,
            })
        return partner
