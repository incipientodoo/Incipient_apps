/** @odoo-module **/

import { Component, useState, onWillStart, useRef } from "@odoo/owl";
import { mountComponent } from "@web/env";
import publicWidget from "@web/legacy/js/public/public_widget";
import { rpc } from "@web/core/network/rpc";

export class MultiImageUploadModal extends Component {
    static template = "incipient_multi_image_portal.MultiImageUploadModal";
    static props = ["resModel", "resId", "onClose"];

    setup() {
        this.state = useState({ 
            images: [],
            csrf_token: odoo.csrf_token || '',
            errorMessage: '',
        });
        this.modalRef = useRef("modal");
        this.formRef = useRef("form");

        onWillStart(async () => {
            await this.loadImages();
        });
    }

    async loadImages() {
        const result = await rpc("/my/upload_images/fetch", {
            res_model: this.props.resModel,
            res_id: this.props.resId,
        });
        this.state.images = result;
    }

    async uploadImages(ev) {
        ev.preventDefault();
        this.state.errorMessage = '';
        const form = this.formRef.el;
        const formData = new FormData(form);
        
        try {
            const response = await fetch(form.action, {
                method: 'POST',
                body: formData,
            });
            
            if (!response.ok) {
                const errorText = await response.text();
                this.state.errorMessage = errorText || `Upload failed with status ${response.status}`;
                return;
            }
            
            await this.loadImages();
            form.reset();
        } catch (e) {
            this.state.errorMessage = "An error occurred during upload.";
        }
    }

    async deleteImage(imageId) {
        if (!confirm("Are you sure you want to delete this image?")) {
            return;
        }
        try {
            const result = await rpc("/my/upload_images/delete", {
                image_id: imageId,
            });
            if (result.error) {
                this.state.errorMessage = result.error;
            } else {
                await this.loadImages();
            }
        } catch (e) {
            this.state.errorMessage = "An error occurred during deletion.";
        }
    }

    close() {
        this.props.onClose();
    }
}

publicWidget.registry.MultiImageUpload = publicWidget.Widget.extend({
    selector: '.js_multi_image_upload_btn',
    events: {
        'click': '_onClick',
    },

    _onClick: async function (ev) {
        ev.preventDefault();
        const resModel = this.$el.data('res-model');
        const resId = this.$el.data('res-id');
        
        const container = document.createElement('div');
        document.body.appendChild(container);
        
        const env = this.env || Component.env;
        
        const app = await mountComponent(MultiImageUploadModal, container, {
            env: env,
            props: {
                resModel: resModel,
                resId: resId,
                onClose: () => {
                    app.destroy();
                    container.remove();
                }
            }
        });
        
        // Use Bootstrap modal API to show it
        const modalEl = container.querySelector('.modal');
        if (modalEl) {
            const modal = new window.Modal(modalEl);
            modal.show();
            
            modalEl.addEventListener('hidden.bs.modal', () => {
                app.destroy();
                container.remove();
            });
        }
    },
});
