# -*- coding: utf-8 -*-
import base64
import imghdr
import io
import logging
from PIL import Image, UnidentifiedImageError
from odoo import http
from odoo.http import request
from odoo.exceptions import AccessError
from odoo.osv import expression
import werkzeug

from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.tools.mimetypes import guess_mimetype

class PortalMultiImageController(http.Controller):

    def _check_access(self, res_model, res_id):
        """ Check if the current portal user has read access to the record. """
        if res_model == 'account.analytic.line':
            domain = request.env['account.analytic.line']._timesheet_get_portal_domain()
            domain = expression.AND([domain, [('id', '=', int(res_id))]])
            return request.env['account.analytic.line'].sudo().search_count(domain) > 0
            
        try:
            # Use CustomerPortal's document check access for strict validation including tokens and rules
            CustomerPortal()._document_check_access(res_model, int(res_id))
            return True
        except AccessError as e:
            logging.getLogger(__name__).warning("AccessError: %s", e)
            return False
        except Exception as e:
            logging.getLogger(__name__).warning("Exception: %s", e)
            return False

    @http.route(['/my/upload_images/fetch'], type='json', auth="user", website=True)
    def fetch_images(self, res_model, res_id, **kw):
        if not self._check_access(res_model, res_id):
            return {'error': 'Access Denied'}
        
        try:
            res_id_int = int(res_id)
        except (ValueError, TypeError):
            return {'error': 'Invalid resource ID'}
            
        images = request.env['portal.multi.image'].sudo().search([
            ('res_model', '=', res_model),
            ('res_id', '=', res_id_int)
        ])
        result = []
        for img in images:
            result.append({
                'id': img.id,
                'name': img.name,
                'image_url': f'/my/upload_images/image/{img.id}'
            })
        return result

    @http.route(['/my/upload_images/delete'], type='json', auth="user", website=True)
    def delete_image(self, image_id, **kw):
        image = request.env['portal.multi.image'].sudo().browse(int(image_id))
        if not image.exists():
            return {'error': 'Image not found'}
        if not self._check_access(image.res_model, image.res_id):
            return {'error': 'Access Denied'}
        
        image.unlink()
        return {'success': True}

    @http.route(['/my/upload_images/image/<int:image_id>'], type='http', auth="user", website=True)
    def fetch_image_secure(self, image_id, **kw):
        image = request.env['portal.multi.image'].sudo().browse(image_id)
        if not image.exists() or not image.image_1920:
            return request.not_found()
        
        # Security: check if current user has access to the parent record
        if not self._check_access(image.res_model, image.res_id):
            return request.make_response("Access Denied", status=403)
            
        image_base64 = base64.b64decode(image.image_1920)
        mimetype = guess_mimetype(image_base64, default='image/png')
        headers = [
            ('Content-Type', mimetype),
            ('Content-Length', str(len(image_base64)))
        ]
        return request.make_response(image_base64, headers)

    @http.route(['/my/upload_images/upload'], type='http', auth="user", methods=['POST'], website=True, csrf=True)
    def upload_images(self, res_model, res_id, **post):
        if not self._check_access(res_model, res_id):
            return request.make_response("Access Denied", status=403)
        
        files = request.httprequest.files.getlist('files')
        
        # Fetch configurations
        max_file_size = int(request.env['ir.config_parameter'].sudo().get_param('incipient_multi_image.max_file_size'))
        max_images = int(request.env['ir.config_parameter'].sudo().get_param('incipient_multi_image.max_images'))
        
        
        try:
            res_id_int = int(res_id)
        except (ValueError, TypeError):
            return request.make_response("Invalid resource ID", status=400)
            
        # Check current image count
        current_image_count = request.env['portal.multi.image'].sudo().search_count([
            ('res_model', '=', res_model),
            ('res_id', '=', res_id_int)
        ])
        
        valid_files = []
        for f in files:
            data = f.read()
            if not data:
                continue
            if len(data) > max_file_size:
                return request.make_response(f"File {f.filename} exceeds maximum size limit.", status=400)
            
            try:
                img = Image.open(io.BytesIO(data))
                img.verify()
                img = Image.open(io.BytesIO(data))
                img.load()
            except Exception:
                return request.make_response(f"File {f.filename} is not a valid image.", status=400)
            
            valid_files.append((f.filename, data))

        if current_image_count + len(valid_files) > max_images:
            return request.make_response(f"Cannot upload more than {max_images} images per record.", status=400)

        for filename, data in valid_files:
            request.env['portal.multi.image'].sudo().create({
                'name': filename,
                'res_model': res_model,
                'res_id': res_id_int,
                'image_1920': base64.b64encode(data),
            })
        return request.make_response("Success", status=200)
