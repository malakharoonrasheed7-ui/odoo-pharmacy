/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { PosStore } from "@point_of_sale/app/services/pos_store";
import { PosOrderline } from "@point_of_sale/app/models/pos_order_line";
import { Orderline } from "@point_of_sale/app/components/orderline/orderline";
import { SelectLotPopup } from "@pos_stock/app/components/popups/select_lot_popup/select_lot_popup";
import { GeneratePrinterData } from "@point_of_sale/app/utils/printer/generate_printer_data";
import { BarcodeReader } from "@point_of_sale/app/services/barcode_reader_service";
import { ProductScreen } from "@point_of_sale/app/screens/product_screen/product_screen";
import { ask } from "@point_of_sale/app/utils/make_awaitable_dialog";

const { DateTime } = luxon;

function gs1DateToLuxon(yymmdd) {
    if (!/^\d{6}$/.test(yymmdd || "")) {
        return null;
    }
    const yy = parseInt(yymmdd.slice(0, 2), 10);
    const mm = parseInt(yymmdd.slice(2, 4), 10);
    let dd = parseInt(yymmdd.slice(4, 6), 10);
    if (mm < 1 || mm > 12) {
        return null;
    }
    const nowYear = DateTime.now().year;
    const currentCentury = Math.floor(nowYear / 100);
    const diff = yy - (nowYear % 100);
    let century = currentCentury;
    if (diff >= 51 && diff <= 99) {
        century = currentCentury - 1;
    } else if (diff >= -99 && diff <= -50) {
        century = currentCentury + 1;
    }
    const year = century * 100 + yy;
    if (dd === 0) {
        const dtMonth = DateTime.fromObject({ year, month: mm, day: 1 });
        if (!dtMonth.isValid) {
            return null;
        }
        dd = dtMonth.daysInMonth;
    }
    const dt = DateTime.fromObject({ year, month: mm, day: dd, hour: 23, minute: 59, second: 59 });
    return dt.isValid ? dt : null;
}

function parsePharmacyGS1Barcode(rawCode) {
    if (!rawCode || typeof rawCode !== "string") {
        return null;
    }
    let cleaned = rawCode.trim().replace(/^\](?:d2|C1|Q3|E0)/, "");
    cleaned = cleaned.replace(/<GS>/g, "\x1d").replace(/\\x1d/g, "\x1d");

    const ais = {};
    if (/\((?:01|10|17|21|240)\)/.test(cleaned)) {
        const regex = /\((\d{2,4})\)([^(]+)/g;
        let match;
        while ((match = regex.exec(cleaned)) !== null) {
            ais[match[1]] = match[2].trim().replace(/\x1d+$/, "");
        }
    } else if (cleaned.startsWith("01") && cleaned.length >= 16 && /^\d{14}/.test(cleaned.slice(2, 16))) {
        let pos = 0;
        const len = cleaned.length;
        while (pos < len) {
            if (cleaned[pos] === "\x1d" || cleaned[pos] === "#") {
                pos += 1;
                continue;
            }
            if (cleaned.startsWith("01", pos) && pos + 16 <= len && /^\d{14}$/.test(cleaned.slice(pos + 2, pos + 16))) {
                ais["01"] = cleaned.slice(pos + 2, pos + 16);
                pos += 16;
            } else if (
                ["17", "11", "13", "15"].includes(cleaned.slice(pos, pos + 2)) &&
                pos + 8 <= len &&
                /^\d{6}$/.test(cleaned.slice(pos + 2, pos + 8))
            ) {
                const ai = cleaned.slice(pos, pos + 2);
                ais[ai] = cleaned.slice(pos + 2, pos + 8);
                pos += 8;
            } else if (cleaned.startsWith("240", pos)) {
                pos += 3;
                let end = len;
                for (const sep of ["\x1d", "#"]) {
                    const idx = cleaned.indexOf(sep, pos);
                    if (idx !== -1 && idx < end) {
                        end = idx;
                    }
                }
                ais["240"] = cleaned.slice(pos, end).trim();
                pos = end < len ? end + 1 : len;
            } else if (["10", "21"].includes(cleaned.slice(pos, pos + 2))) {
                const ai = cleaned.slice(pos, pos + 2);
                pos += 2;
                let end = len;
                for (const sep of ["\x1d", "#"]) {
                    const idx = cleaned.indexOf(sep, pos);
                    if (idx !== -1 && idx < end) {
                        end = idx;
                    }
                }
                let segment = cleaned.slice(pos, end);
                if (!ais["17"]) {
                    const mExp = segment.match(/17\d{2}(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])(?=$|240|21|11|13|15)/);
                    if (mExp) {
                        end = pos + mExp.index;
                        segment = cleaned.slice(pos, end);
                    }
                }
                const m240 = segment.match(/240(?=[A-Za-z])/);
                if (m240) {
                    end = pos + m240.index;
                    segment = cleaned.slice(pos, end);
                }
                if (ai === "10" && !ais["21"] && end === len) {
                    const mSer = segment.match(/^([A-Za-z]{1,5}[-/]?\d{2,6})21([A-Z0-9]{8,20})$/);
                    if (mSer) {
                        segment = mSer[1];
                        end = pos + segment.length;
                    }
                }
                ais[ai] = segment.trim();
                pos = end < len && (cleaned[end] === "\x1d" || cleaned[end] === "#") ? end + 1 : end;
            } else {
                break;
            }
        }
    }

    if (!ais["01"]) {
        return null;
    }

    const gtin = ais["01"];
    const canonical = gtin.length === 14 && gtin.startsWith("0") ? gtin.slice(1) : gtin;
    const expDt = ais["17"] ? gs1DateToLuxon(ais["17"]) : null;
    return {
        gtin,
        canonical,
        lotName: ais["10"] || false,
        serial: ais["21"] || false,
        expiryIso: expDt ? expDt.toFormat("yyyy-MM-dd HH:mm:ss") : false,
    };
}

function formatPharmacyExpiryDate(expDateValue) {
    if (!expDateValue) {
        return false;
    }
    const dt = deserializeDateTime(expDateValue);
    if (!dt || !dt.isValid) {
        return false;
    }
    return dt.toFormat("dd-MMM-yyyy");
}

function evaluateLotExpiry(lotRecord) {
    if (!lotRecord) {
        return { isExpired: false, isCritical: false, daysToExpire: 9999 };
    }
    if (lotRecord.expiry_status === "expired" || lotRecord.is_expired_blocked) {
        return {
            isExpired: true,
            isCritical: false,
            daysToExpire: lotRecord.days_to_expire ?? 0,
        };
    }
    if (lotRecord.expiry_status === "critical_expiry") {
        return {
            isExpired: false,
            isCritical: true,
            daysToExpire: lotRecord.days_to_expire ?? 0,
        };
    }
    if (lotRecord.expiration_date) {
        const expDt = deserializeDateTime(lotRecord.expiration_date);
        if (expDt && expDt.isValid) {
            const days = Math.floor(expDt.startOf("day").diff(DateTime.now().startOf("day"), "days").days);
            if (days <= 0 || expDt.ts <= DateTime.now().ts) {
                return { isExpired: true, isCritical: false, daysToExpire: days };
            }
            if (days <= 30) {
                return { isExpired: false, isCritical: true, daysToExpire: days };
            }
            return { isExpired: false, isCritical: false, daysToExpire: days };
        }
    }
    return { isExpired: false, isCritical: false, daysToExpire: 9999 };
}

patch(PosStore.prototype, {
    _findPharmacyLot(product, lotName) {
        if (!product || !lotName || !this.models?.["stock.lot"]) {
            return null;
        }
        return (
            this.models["stock.lot"].find(
                (lot) =>
                    lot.name === lotName &&
                    (lot.product_id?.id === product.id || lot.raw?.product_id === product.id)
            ) || null
        );
    },

    _checkPharmacyLotStatus(product, lotName, lotMeta = null) {
        const lotRecord = lotMeta || this._findPharmacyLot(product, lotName);
        const status = evaluateLotExpiry(lotRecord);
        if (status.isExpired) {
            this.notification.add(
                _t("Expired batch/lot '%s' is blocked and cannot be sold.", lotName),
                { type: "danger", sticky: false }
            );
            return { blocked: true, ...status };
        }
        if (status.isCritical) {
            this.notification.add(
                _t(
                    "Warning: Batch '%s' expires in %s day(s).",
                    lotName,
                    status.daysToExpire
                ),
                { type: "warning", sticky: false }
            );
        }
        return { blocked: false, ...status };
    },

    showNotificationIfLotExpired(lotName, lotExpDate = null) {
        if (!lotExpDate) {
            return;
        }
        const status = evaluateLotExpiry({ expiration_date: lotExpDate });
        if (status.isExpired) {
            this.notification.add(
                _t("Expired batch/lot '%s' is blocked and cannot be sold.", lotName),
                { type: "danger", sticky: false }
            );
        } else if (status.isCritical) {
            this.notification.add(
                _t("Warning: Batch '%s' expires in %s day(s).", lotName, status.daysToExpire),
                { type: "warning", sticky: false }
            );
        }
    },

    async addLineToOrder(vals, order, opts = {}, configure = true) {
        const productTemplate =
            typeof vals.product_tmpl_id === "number"
                ? this.data.models["product.template"].get(vals.product_tmpl_id)
                : vals.product_tmpl_id;

        if (
            configure &&
            !opts.skipRxWarning &&
            !order.preset_id?.is_return &&
            productTemplate?.prescription_required
        ) {
            const confirmed = await ask(this.dialog, {
                title: _t("Prescription Required (Rx)"),
                body: _t(
                    "Prescription Required (Rx): Verify doctor's prescription before dispensing this medicine (%s).",
                    productTemplate.display_name || productTemplate.name
                ),
                confirmLabel: _t("Verified & Add"),
                cancelLabel: _t("Cancel"),
            });
            if (!confirmed) {
                return;
            }
        }
        return await super.addLineToOrder(...arguments);
    },

    async configureNewOrderLine(productTemplate, vals, values, order, opts = {}, configure = true) {
        const code = opts.code;
        if (code && code.type === "lot" && values.product_tmpl_id?.isTracked()) {
            const matchedLot = this._findPharmacyLot(values.product_id, code.code);
            const fallbackMeta = opts.pharmacyGs1Expiry
                ? { expiration_date: opts.pharmacyGs1Expiry }
                : null;
            const check = this._checkPharmacyLotStatus(
                values.product_id,
                code.code,
                matchedLot || fallbackMeta
            );
            if (check.blocked) {
                return null;
            }
        } else if (
            opts.pharmacyFefoAutoSelect &&
            values.product_tmpl_id?.isTracked() &&
            values.product_id?.tracking === "lot"
        ) {
            try {
                const existingLots = await this.data.call("pos.order.line", "get_existing_lots", [
                    this.company.id,
                    this.config.id,
                    values.product_id.id,
                ]);
                if (existingLots?.length) {
                    const validLots = existingLots
                        .filter((lot) => !evaluateLotExpiry(lot).isExpired)
                        .sort((a, b) => {
                            if (!a.expiration_date && !b.expiration_date) {
                                return 0;
                            }
                            if (!a.expiration_date) {
                                return 1;
                            }
                            if (!b.expiration_date) {
                                return -1;
                            }
                            return a.expiration_date < b.expiration_date ? -1 : 1;
                        });
                    if (!validLots.length) {
                        this.notification.add(
                            _t(
                                "All available batches for '%s' are expired and blocked.",
                                values.product_id.display_name
                            ),
                            { type: "danger", sticky: false }
                        );
                        return null;
                    }
                    const fefoLot = validLots[0];
                    this._checkPharmacyLotStatus(values.product_id, fefoLot.name, fefoLot);
                    values.pack_lot_ids = [["create", { lot_name: fefoLot.name }]];
                    return {
                        modifiedPackLotLines: {},
                        newPackLotLines: [{ lot_name: fefoLot.name }],
                    };
                }
            } catch (_err) {
                // Fall back to standard POS lot popup handling if RPC fails
            }
        }
        return await super.configureNewOrderLine(...arguments);
    },

    async editLots(product, packLotLinesToEdit) {
        const result = await super.editLots(...arguments);
        if (!result) {
            return result;
        }
        const lotNames = [
            ...Object.values(result.modifiedPackLotLines || {}),
            ...(result.newPackLotLines || []).map((l) => l.lot_name),
        ].filter(Boolean);

        for (const lotName of lotNames) {
            const check = this._checkPharmacyLotStatus(product, lotName);
            if (check.blocked) {
                return null;
            }
        }
        return result;
    },
});

patch(SelectLotPopup.prototype, {
    setup() {
        super.setup(...arguments);
        this.pos = this.env.services.pos;
    },

    _findOptionOrLot(lotName) {
        const opt = (this.props.options || []).find((o) => o.name === lotName);
        if (opt) {
            return opt;
        }
        if (this.pos?.models?.["stock.lot"]) {
            return this.pos.models["stock.lot"].find((l) => l.name === lotName) || null;
        }
        return null;
    },

    _isOptionExpired(option) {
        return evaluateLotExpiry(option).isExpired;
    },

    getSources() {
        return [
            {
                options: (currentInput) => {
                    const filteredOptions = (this.props.options || []).filter(
                        (option) =>
                            !this._isOptionExpired(option) &&
                            option.name.includes(currentInput) &&
                            !this.state.values.some((value) => value.text === option.name)
                    );
                    if (filteredOptions.length) {
                        return filteredOptions.map((option) => ({
                            label: option.name,
                            onSelect: () =>
                                this.onSelect({
                                    create: true,
                                    id: option.id,
                                    label: option.name,
                                    expiration_date: option.expiration_date,
                                    expiry_status: option.expiry_status,
                                    days_to_expire: option.days_to_expire,
                                    is_expired_blocked: option.is_expired_blocked,
                                }),
                        }));
                    } else if (this.props.customInput && currentInput) {
                        const label = _t("Create Lot/Serial number...");
                        return [
                            {
                                label,
                                onSelect: () =>
                                    this.onSelect({
                                        create: true,
                                        currentInput,
                                        id: currentInput,
                                        label,
                                    }),
                            },
                        ];
                    } else {
                        return [
                            {
                                label: _t("No valid Lot/Serial number found..."),
                                onSelect: () => this.onSelect({ create: false }),
                            },
                        ];
                    }
                },
            },
        ];
    },

    onSelect(lot) {
        const lotName = lot.currentInput || lot.label;
        if (lot.create && lotName) {
            const lotMeta = lot.expiry_status || lot.expiration_date ? lot : this._findOptionOrLot(lotName);
            const status = evaluateLotExpiry(lotMeta);
            if (status.isExpired) {
                this.notification.add(
                    _t("Expired batch/lot '%s' is blocked and cannot be selected.", lotName),
                    { type: "danger", sticky: false }
                );
                return;
            }
            if (status.isCritical) {
                this.notification.add(
                    _t("Warning: Batch '%s' expires in %s day(s).", lotName, status.daysToExpire),
                    { type: "warning", sticky: false }
                );
            }
        }
        return super.onSelect(...arguments);
    },

    confirm() {
        const currentInput = (this.state.value || "").trim();
        if (currentInput) {
            const status = evaluateLotExpiry(this._findOptionOrLot(currentInput));
            if (status.isExpired) {
                this.notification.add(
                    _t("Expired batch/lot '%s' is blocked and cannot be selected.", currentInput),
                    { type: "danger", sticky: false }
                );
                this.state.value = "";
                return;
            }
        }
        for (const item of this.state.values) {
            const status = evaluateLotExpiry(this._findOptionOrLot(item.text));
            if (status.isExpired) {
                this.notification.add(
                    _t("Expired batch/lot '%s' is blocked and cannot be selected.", item.text),
                    { type: "danger", sticky: false }
                );
                return;
            }
        }
        return super.confirm(...arguments);
    },
});

patch(PosOrderline.prototype, {
    getPharmacyLotDetails() {
        if (!this.pack_lot_ids?.length) {
            return [];
        }
        const product = this.product_id;
        const stockLots = this.models?.["stock.lot"];
        return this.pack_lot_ids
            .filter((packLot) => packLot.lot_name)
            .map((packLot) => {
                const matchedLot = stockLots?.find(
                    (lot) =>
                        lot.name === packLot.lot_name &&
                        (lot.product_id?.id === product?.id || lot.raw?.product_id === product?.id)
                );
                return {
                    lot_name: packLot.lot_name,
                    expiration_date: formatPharmacyExpiryDate(matchedLot?.expiration_date),
                };
            });
    },

    getDisplayData() {
        const data = super.getDisplayData ? super.getDisplayData(...arguments) : {};
        const tmpl = this.product_id?.product_tmpl_id;
        const lotDetails = this.getPharmacyLotDetails();
        return {
            ...data,
            generic_salt: tmpl?.generic_salt || this.product_id?.generic_salt || false,
            strength: tmpl?.strength || this.product_id?.strength || false,
            rack_location: tmpl?.rack_location || this.product_id?.rack_location || false,
            prescription_required: Boolean(
                tmpl?.prescription_required || this.product_id?.prescription_required
            ),
            pharmacy_lot_details: lotDetails,
        };
    },
});

patch(Orderline.prototype, {
    get infoListClasses() {
        const vals = this.lineScreenValues;
        if (vals.pharmacyMeta || vals.pharmacyLotDetails?.length) {
            return "gap-2 mt-1";
        }
        return super.infoListClasses;
    },

    get lineScreenValues() {
        const values = super.lineScreenValues;
        if (!Object.keys(values).length) {
            return values;
        }
        const product = this.line.product_id;
        const tmpl = product?.product_tmpl_id;
        const parts = [];
        if (tmpl?.prescription_required || product?.prescription_required) {
            parts.push(_t("[Rx]"));
        }
        const genericSalt = tmpl?.generic_salt || product?.generic_salt;
        const strength = tmpl?.strength || product?.strength;
        const rackLocation = tmpl?.rack_location || product?.rack_location;
        if (genericSalt) {
            parts.push(genericSalt);
        }
        if (strength) {
            parts.push(strength);
        }
        if (rackLocation) {
            parts.push(_t("Rack: %s", rackLocation));
        }
        values.pharmacyMeta = parts.length ? parts.join(" • ") : false;
        const lotDetails = this.line.getPharmacyLotDetails();
        values.pharmacyLotDetails = lotDetails.length ? lotDetails : false;
        return values;
    },
});

patch(GeneratePrinterData.prototype, {
    generateLineData() {
        return super.generateLineData().map((line, index) => {
            const orderLine = this.order.lines[index];
            const lotDetails = orderLine?.getPharmacyLotDetails?.() || [];
            line.pharmacy_lot_details = lotDetails.length ? lotDetails : false;
            if (lotDetails.length) {
                line.lot_names = false;
            }
            return line;
        });
    },
});

patch(BarcodeReader.prototype, {
    async _scan(code) {
        if (!code) {
            return;
        }
        const gs1 = parsePharmacyGS1Barcode(code);
        if (gs1) {
            const cbMaps = this.exclusiveCbMap ? [this.exclusiveCbMap] : [...this.cbMaps];
            const parsedResults = [
                {
                    type: "product",
                    code: gs1.gtin,
                    base_code: gs1.gtin,
                    pharmacyGs1: gs1,
                },
            ];
            if (gs1.lotName) {
                parsedResults.push({
                    type: "lot",
                    code: gs1.lotName,
                    base_code: gs1.lotName,
                    pharmacyGs1: gs1,
                });
            }
            if (gs1.expiryIso) {
                parsedResults.push({
                    type: "expiration_date",
                    code: gs1.expiryIso,
                    value: gs1.expiryIso,
                });
            }
            if (gs1.serial) {
                parsedResults.push({
                    type: "serial",
                    code: gs1.serial,
                    base_code: gs1.serial,
                });
            }
            for (const cbMap of cbMaps) {
                if (cbMap.gs1) {
                    await cbMap.gs1(parsedResults);
                }
            }
            return;
        }
        return await super._scan(...arguments);
    },
});

patch(ProductScreen.prototype, {
    async _getProductByBarcode(code) {
        let product = await super._getProductByBarcode(...arguments);
        if (product || !code?.base_code) {
            return product;
        }

        const raw = code.base_code;
        const candidates = [];
        if (raw.length === 14 && raw.startsWith("0")) {
            candidates.push(raw.slice(1));
        }
        if (raw.length === 14 && raw.startsWith("00")) {
            candidates.push(raw.slice(2));
        }
        if (raw.length === 13) {
            candidates.push("0" + raw);
        }
        if (raw.length === 12) {
            candidates.push("0" + raw, "00" + raw);
        }

        for (const cand of candidates) {
            product = this.pos.models["product.product"].getBy("barcode", cand);
            if (product) {
                return product;
            }
        }

        if (candidates.length) {
            await this.pos.loadNewProducts([["product_variant_ids.barcode", "in", candidates]]);
            for (const cand of candidates) {
                product = this.pos.models["product.product"].getBy("barcode", cand);
                if (product) {
                    return product;
                }
            }
        }
        return null;
    },

    async _barcodeProductAction(code) {
        const product = await this._getProductByBarcode(code);
        if (!product) {
            this.sound.play("scan-error");
            this.barcodeReader.showNotFoundNotification(code);
            return;
        }
        this.sound.play("beep");

        if (!(await this.pos.canAddProductToCurrentOrder(product.product_tmpl_id))) {
            return;
        }

        const allocation = this.pos.autoCourseAllocation(product);
        const line = await this.pos.addLineToCurrentOrder(
            { product_id: product, product_tmpl_id: product.product_tmpl_id },
            { code, pharmacyFefoAutoSelect: true },
            product.needToConfigure()
        );
        this.pos.cleanAutoCourseAllocation(line, allocation);

        this.numberBuffer.reset();
        if (line) {
            this.showOptionalProductPopupIfNeeded(product);
        }
    },

    async _barcodeGS1Action(parsed_results) {
        const productBarcode = parsed_results.find((element) => element.type === "product");
        const lotBarcode = parsed_results.find((element) => element.type === "lot");
        const expBarcode = parsed_results.find((element) => element.type === "expiration_date");
        const qty = parsed_results.find((element) => element.type === "quantity");
        const product = await this._getProductByBarcode(productBarcode);

        if (!product) {
            this.sound.play("scan-error");
            this.barcodeReader.showNotFoundNotification(productBarcode);
            return;
        }

        const lotName = lotBarcode?.code || false;
        const matchedLot = lotName ? this.pos._findPharmacyLot(product, lotName) : null;
        const expMeta = expBarcode?.value ? { expiration_date: expBarcode.value } : null;

        if (matchedLot || expMeta) {
            const status = evaluateLotExpiry(matchedLot || expMeta);
            if (status.isExpired) {
                this.notification.add(
                    _t(
                        "Expired batch/lot '%s' is blocked and cannot be sold.",
                        lotName || product.display_name
                    ),
                    { type: "danger", sticky: false }
                );
                this.sound.play("scan-error");
                return;
            }
            if (!product.product_tmpl_id?.isTracked() && status.isCritical) {
                this.notification.add(
                    _t(
                        "Warning: Batch '%s' expires in %s day(s).",
                        lotName || product.display_name,
                        status.daysToExpire
                    ),
                    { type: "warning", sticky: false }
                );
            }
        }

        this.sound.play("beep");

        if (!(await this.pos.canAddProductToCurrentOrder(product.product_tmpl_id))) {
            return;
        }

        const vals = { product_id: product, product_tmpl_id: product.product_tmpl_id };
        if (
            qty &&
            product.uom_id &&
            qty.rule?.associated_uom_id &&
            product.uom_id.id == qty.rule.associated_uom_id[0]
        ) {
            vals.qty = qty.value;
        }

        const line = await this.pos.addLineToCurrentOrder(
            vals,
            {
                code: lotBarcode,
                pharmacyFefoAutoSelect: !lotBarcode,
                pharmacyGs1Expiry: expBarcode?.value || false,
            },
            product.needToConfigure()
        );
        this.numberBuffer.reset();
        if (line) {
            this.showOptionalProductPopupIfNeeded(product);
        }
    },
});
