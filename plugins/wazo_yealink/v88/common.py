# Copyright 2011-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import logging
import os.path
import re

try:
    from wazo_provd import plugins, synchronize, tzinform
    from wazo_provd.devices.config import RawConfigError
    from wazo_provd.devices.ident import RequestType
    from wazo_provd.devices.pgasso import BasePgAssociator, DeviceSupport
    from wazo_provd.plugins import (
        FetchfwPluginHelper,
        StandardPlugin,
        TemplatePluginHelper,
    )
    from wazo_provd.servers.http import HTTPNoListingFileService
    from wazo_provd.servers.http_site import Request
    from wazo_provd.util import format_mac, norm_mac
except ImportError:
    # Compatibility with wazo < 24.02
    from provd import plugins, synchronize, tzinform
    from provd.devices.config import RawConfigError
    from provd.devices.ident import RequestType
    from provd.devices.pgasso import BasePgAssociator, DeviceSupport
    from provd.plugins import FetchfwPluginHelper, StandardPlugin, TemplatePluginHelper
    from provd.servers.http import HTTPNoListingFileService
    from provd.servers.http_site import Request
    from provd.util import format_mac, norm_mac

from twisted.internet import defer

logger = logging.getLogger('plugin.wazo-yealink')

KNOWN_MAC_PREFIXES = (
    b'001565',
    b'e434d7',
    b'805ec0',
    b'805e0c',  # NOTE(afournier): not a mistake
    b'249ad8',
    b'3497d7',
    b'44dbd2',
    b'644f56',
    b'b061a9',
    b'c4fc22',
    b'ec1da9',
    b'f01653',
)


class BaseYealinkHTTPDeviceInfoExtractor:
    _UA_REGEX_LIST = [
        re.compile(r'^[yY]ealink\s+SIP-(\w+)\s+([\d.]+)\s+([\da-fA-F:]{17})$'),
        re.compile(
            r'^[yY]ealink\s+(W[789][05](?:DM|B))\s+([\d.]+)\s+([\da-fA-F:]{17})$'
        ),
        re.compile(r'^[yY]ealink\s+SIP(?: VP)?-(\w+)\s+([\d.]+)\s+([\da-fA-F:]{17})$'),
        re.compile(r'^[yY]ealink\s+(W60B)\s+([\d.]+)\s+([\da-fA-F:]{17})$'),
        re.compile(r'(VP530P?|W60B)\s+([\d.]+)\s+([\da-fA-F:]{17})$'),
        re.compile(r'[yY]ealink-(\w+)\s+([\d.]+)\s+([\d.]+)$'),
        re.compile(r'^[yY]ealink\s+(AX83H?|AX86R)\s+([\d.]+)\s+([\da-fA-F:]{17})$'),
    ]

    def extract(self, request: Request, request_type: RequestType):
        return defer.succeed(self._do_extract(request))

    def _do_extract(self, request: Request):
        ua = request.getHeader(b'User-Agent')
        if ua:
            return self._extract_from_ua(ua.decode('ascii'))
        return self._extract_from_path(request)

    def _extract_from_ua(self, ua: str):
        # HTTP User-Agent:
        #   "Yealink W90DM 130.87.0.10 80:5e:c0:d9:c7:44"
        #   "Yealink W70B 146.87.0.15 80:5e:0c:1d:65:4e"
        #   "Yealink W80B 103.87.0.10 24:9a:d8:d1:a6:31"
        #   "Yealink W80DM 103.87.0.10 24:9a:d8:d1:a6:31"
        #   "Yealink W75B 175.87.0.10 24:9a:d8:df:fb:11"

        for UA_REGEX in self._UA_REGEX_LIST:
            m = UA_REGEX.match(ua)
            if m:
                model, version, raw_mac = m.groups()
                device_info = {
                    'vendor': 'Yealink',
                    'model': model,
                    'version': version,
                }
                try:
                    device_info['mac'] = norm_mac(raw_mac)
                except ValueError as e:
                    logger.warning(
                        'Could not normalize MAC address "%s": %s', raw_mac, e
                    )
                return device_info
        return None

    def _extract_from_path(self, request: Request) -> dict[str, str] | None:
        if request.path[1:7] in KNOWN_MAC_PREFIXES:
            raw_mac = request.path[1:-4]
            try:
                return {'vendor': 'Yealink', 'mac': norm_mac(raw_mac.decode('ascii'))}
            except ValueError as e:
                logger.warning('Could not normalize MAC address "%s": %s', raw_mac, e)
        return None


class BaseYealinkPgAssociator(BasePgAssociator):
    def __init__(self, model_info):
        # model_info is a dictionary which keys are model IDs and values
        # are dictionaries with all info for this model, including version
        super().__init__()
        self._model_info = model_info
        self._model_versions = self._model_versions_from_info(model_info)

    def _model_versions_from_info(self, model_info: dict) -> dict:
        return {model: info['version'] for model, info in model_info.items()}

    def _do_associate(
        self, vendor: str, model: str | None, version: str | None
    ) -> DeviceSupport:
        if vendor == 'Yealink':
            if model in self._model_versions:
                if version == self._model_versions[model]:
                    return DeviceSupport.EXACT
                return DeviceSupport.COMPLETE
            return DeviceSupport.PROBABLE
        return DeviceSupport.IMPROBABLE


class BaseYealinkPlugin(StandardPlugin):
    _ENCODING = 'UTF-8'
    _LOCALE = {
        'de_DE': ('German', 'Germany', '2'),
        'en_US': ('English', 'United States', '0'),
        'es_ES': ('Spanish', 'Spain', '6'),
        'fr_FR': ('French', 'France', '1'),
        'fr_CA': ('French', 'United States', '1'),
        'it_IT': ('Italian', 'Italy', '3'),
    }
    _SIP_DTMF_MODE = {
        'RTP-in-band': '0',
        'RTP-out-of-band': '1',
        'SIP-INFO': '2',
    }
    _SIP_TRANSPORT = {
        'udp': '0',
        'tcp': '1',
        'tls': '2',
    }
    _SIP_TRANSPORT_DEF = '0'
    _NB_SIP_ACCOUNTS = {
        'W70B': 10,
        'W75B': 20,
        'W75DM': 20,
        'W80B': 100,
        'W80DM': 100,
        'W90B': 250,
        'W90DM': 250,
    }
    _SENSITIVE_FILENAME_REGEX = re.compile(r'^[0-9a-f]{12}\.cfg')

    def __init__(self, app, plugin_dir, gen_cfg, spec_cfg):
        super().__init__(app, plugin_dir, gen_cfg, spec_cfg)

        self._tpl_helper = TemplatePluginHelper(plugin_dir)

        downloaders = FetchfwPluginHelper.new_downloaders(gen_cfg.get('proxies'))
        fetchfw_helper = FetchfwPluginHelper(plugin_dir, downloaders)

        self.services = fetchfw_helper.services()
        self.http_service = HTTPNoListingFileService(self._tftpboot_dir)

    http_dev_info_extractor = BaseYealinkHTTPDeviceInfoExtractor()

    def _update_sip_lines(self, raw_config):
        for line_no, line in raw_config['sip_lines'].items():
            # set line number
            line['XX_line_no'] = int(line_no)
            # set dtmf inband transfer
            dtmf_mode = line.get('dtmf_mode') or raw_config.get('sip_dtmf_mode')
            if dtmf_mode in self._SIP_DTMF_MODE:
                line['XX_dtmf_type'] = self._SIP_DTMF_MODE[dtmf_mode]
            # set voicemail
            if 'voicemail' not in line and 'exten_voicemail' in raw_config:
                line['voicemail'] = raw_config['exten_voicemail']
            # set proxy_ip
            if 'proxy_ip' not in line:
                line['proxy_ip'] = raw_config['sip_proxy_ip']
            # set proxy_port
            if 'proxy_port' not in line and 'sip_proxy_port' in raw_config:
                line['proxy_port'] = raw_config['sip_proxy_port']
            # set SIP template to use
            template_id = (
                raw_config['XX_templates']
                .get((line.get('proxy_ip'), line.get('proxy_port', 5060)), {})
                .get('id')
            )
            line['XX_template_id'] = template_id or 1

    def _add_sip_templates(self, raw_config):
        templates = dict()
        template_number = 1
        for line_no, line in raw_config['sip_lines'].items():
            proxy_ip = line.get('proxy_ip') or raw_config.get('sip_proxy_ip')
            proxy_port = line.get('proxy_port') or raw_config.get('sip_proxy_port')
            backup_proxy_ip = line.get('backup_proxy_ip') or raw_config.get(
                'sip_backup_proxy_ip'
            )
            backup_proxy_port = line.get('backup_proxy_port') or raw_config.get(
                'sip_backup_proxy_port'
            )
            if (proxy_ip, proxy_port) not in templates:
                templates[(proxy_ip, proxy_port)] = {
                    'id': template_number,
                    'proxy_ip': proxy_ip,
                    'proxy_port': proxy_port,
                    'backup_proxy_ip': backup_proxy_ip,
                    'backup_proxy_port': backup_proxy_port,
                }
            template_number += 1
        raw_config['XX_templates'] = templates

    def _add_country_and_lang(self, raw_config):
        locale = raw_config.get('locale')
        if locale in self._LOCALE:
            (
                raw_config['XX_lang'],
                raw_config['XX_country'],
                raw_config['XX_handset_lang'],
            ) = self._LOCALE[locale]

    def _format_dst_change(self, dst_change):
        day, month, time = dst_change['day'], dst_change['month'], dst_change['time']
        if day.startswith('D'):
            return f'{month:02d}/{int(day[1:]):02d}/{time.as_hours:02d}'
        week, weekday = list(map(int, day[1:].split('.')))
        return f'{month:d}/{week:d}/{weekday:d}/{time.as_hours:d}'

    def _format_tz_info(self, tzinfo):
        lines = [
            f'local_time.time_zone = {min(max(tzinfo["utcoffset"].as_hours, -11), 12):+d}'
        ]
        if tzinfo['dst'] is None:
            lines.append('local_time.summer_time = 0')
        else:
            lines.append('local_time.summer_time = 1')
            if tzinfo['dst']['start']['day'].startswith('D'):
                lines.append('local_time.dst_time_type = 0')
            else:
                lines.append('local_time.dst_time_type = 1')
            lines.append(
                f'local_time.start_time = {self._format_dst_change(tzinfo["dst"]["start"])}'
            )
            lines.append(
                f'local_time.end_time = {self._format_dst_change(tzinfo["dst"]["end"])}'
            )
            lines.append(f'local_time.offset_time = {tzinfo["dst"]["save"].as_minutes}')
        return '\n'.join(lines)

    def _add_timezone(self, raw_config):
        if 'timezone' in raw_config:
            try:
                tzinfo = tzinform.get_timezone_info(raw_config['timezone'])
            except tzinform.TimezoneNotFoundError as e:
                logger.warning('Unknown timezone: %s', e)
            else:
                raw_config['XX_timezone'] = self._format_tz_info(tzinfo)

    def _add_sip_transport(self, raw_config):
        raw_config['XX_sip_transport'] = self._SIP_TRANSPORT.get(
            raw_config.get('sip_transport'), self._SIP_TRANSPORT_DEF
        )

    def _add_xx_sip_lines(self, device, raw_config):
        sip_lines = raw_config['sip_lines']
        sip_accounts = self._get_sip_accounts(device.get('model'))
        if not sip_accounts:
            xx_sip_lines = dict(sip_lines)
        else:
            xx_sip_lines = {}
            for line_no in range(1, sip_accounts + 1):
                str_line_no = str(line_no)
                xx_sip_lines[str_line_no] = sip_lines.get(str_line_no)
        raw_config['XX_sip_lines'] = xx_sip_lines

    def _get_sip_accounts(self, model):
        return self._NB_SIP_ACCOUNTS.get(model)

    def _add_xivo_phonebook_url(self, raw_config):
        plugins.add_xivo_phonebook_url(
            raw_config, 'yealink', entry_point='lookup', qs_suffix='term=#SEARCH'
        )

    def _add_wazo_phoned_user_service_url(self, raw_config, service):
        if hasattr(plugins, 'add_wazo_phoned_user_service_url'):
            plugins.add_wazo_phoned_user_service_url(raw_config, 'yealink', service)

    def _add_server_url(self, raw_config):
        if raw_config.get('http_base_url'):
            _, _, remaining_url = raw_config['http_base_url'].partition('://')
            raw_config['XX_server_url'] = raw_config['http_base_url']
            raw_config['XX_server_url_without_scheme'] = remaining_url
        else:
            base_url = f"{raw_config['ip']}:{raw_config['http_port']}"
            raw_config['XX_server_url_without_scheme'] = base_url
            raw_config['XX_server_url'] = f"http://{base_url}"

    def _add_firmware_url(self, device, raw_config):
        device_model = device.get('model')
        if not device_model:
            logger.warning('the device has no model')
            return

        model_info = self._MODEL_INFO.get(device.get('model'))
        if not model_info:
            logger.warning('no model information for "%s"', device_model)
            return

        raw_config['XX_fw_filename'] = model_info['firmware']
        handset_fw = model_info.get('handsets_fw')
        if handset_fw:
            raw_config['XX_handsets_fw'] = handset_fw

    def _dev_specific_filename(self, device: dict[str, str]) -> str:
        # Return the device specific filename (not pathname) of device
        formatted_mac = format_mac(device['mac'], separator='')
        return f'{formatted_mac}.cfg'

    def _check_config(self, raw_config):
        if 'http_port' not in raw_config:
            raise RawConfigError('only support configuration via HTTP')

    def _check_device(self, device):
        if 'mac' not in device:
            raise Exception('MAC address needed for device configuration')

    def configure(self, device, raw_config):
        self._check_config(raw_config)
        self._check_device(device)
        filename = self._dev_specific_filename(device)
        tpl = self._tpl_helper.get_dev_template(filename, device)

        self._add_country_and_lang(raw_config)
        self._add_timezone(raw_config)
        self._add_sip_transport(raw_config)
        self._add_sip_templates(raw_config)
        self._update_sip_lines(raw_config)
        self._add_xx_sip_lines(device, raw_config)
        self._add_xivo_phonebook_url(raw_config)
        self._add_wazo_phoned_user_service_url(raw_config, 'dnd')
        self._add_server_url(raw_config)
        self._add_firmware_url(device, raw_config)
        raw_config['XX_options'] = device.get('options', {})

        path = os.path.join(self._tftpboot_dir, filename)
        self._tpl_helper.dump(tpl, raw_config, path, self._ENCODING)

    def deconfigure(self, device):
        path = os.path.join(self._tftpboot_dir, self._dev_specific_filename(device))
        try:
            os.remove(path)
        except OSError as e:
            # ignore
            logger.info('error while removing file: %s', e)

    def synchronize(self, device, raw_config):
        return synchronize.standard_sip_synchronize(device)

    def get_remote_state_trigger_filename(self, device):
        if 'mac' not in device:
            return None
        return self._dev_specific_filename(device)

    def is_sensitive_filename(self, filename):
        return bool(self._SENSITIVE_FILENAME_REGEX.match(filename))
