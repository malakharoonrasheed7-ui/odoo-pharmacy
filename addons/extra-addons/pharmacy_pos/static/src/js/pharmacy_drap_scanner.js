/** @odoo-module **/

import { scanBarcode } from "@web/core/barcode/barcode_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { CharField, charField } from "@web/views/fields/char/char_field";

export class PharmacyCameraBarcodeField extends CharField {
    static template = "pharmacy_pos.CameraBarcodeCharField";

    setup() {
        super.setup();
        this.notification = useService("notification");
    }

    async onScanWithCamera() {
        if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
            this.notification.add(
                _t("Camera scanning requires HTTPS or localhost and permission to use the camera."),
                { type: "warning" }
            );
            return;
        }
        try {
            const scannedValue = await scanBarcode(this.env);
            if (scannedValue) {
                await this.props.record.update({ [this.props.name]: scannedValue });
            }
        } catch (error) {
            this.notification.add(
                error.message || _t("Could not open the camera scanner. Check browser camera permissions."),
                { type: "warning" }
            );
        }
    }
}

registry.category("fields").add("pharmacy_camera_barcode", {
    ...charField,
    component: PharmacyCameraBarcodeField,
});
