# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

from textwrap import dedent
from typing import Any
from unittest.mock import MagicMock, patch, sentinel

import pytest
from wazo_provd.devices.config import RawConfigError
from wazo_provd.devices.pgasso import DeviceSupport
from wazo_provd.tzinform import TimezoneNotFoundError

from ..common import BaseYealinkHTTPDeviceInfoExtractor, BaseYealinkPgAssociator


class TestInfoExtraction:
    http_info_extractor: BaseYealinkHTTPDeviceInfoExtractor

    @classmethod
    def setup_class(cls):
        cls.http_info_extractor = BaseYealinkHTTPDeviceInfoExtractor()

    def _mock_request(self, ua: bytes | None = None, path: bytes | None = None):
        request = MagicMock()
        request.getHeader = MagicMock(return_value=ua)
        request.path = path
        return request

    def test_http_ua_extractor_when_all_info(self):
        ua_info = {
            b'Yealink W70B 146.88.0.10 80:5e:0c:12:34:56': ('W70B', '146.88.0.10'),
            b'Yealink W75B 175.88.0.25 80:5e:0c:12:34:56': ('W75B', '175.88.0.25'),
            b'Yealink W75DM 175.88.0.25 80:5e:0c:12:34:56': ('W75DM', '175.88.0.25'),
            b'Yealink W80B 103.88.0.25 80:5e:0c:12:34:56': ('W80B', '103.88.0.25'),
            b'Yealink W80DM 103.88.0.25 80:5e:0c:12:34:56': ('W80DM', '103.88.0.25'),
            b'Yealink W90B 130.88.0.25 80:5e:0c:12:34:56': ('W90B', '130.88.0.25'),
            b'Yealink W90DM 130.88.0.25 80:5e:0c:12:34:56': ('W90DM', '130.88.0.25'),
        }

        for ua, (model, version) in ua_info.items():
            result = self.http_info_extractor._do_extract(self._mock_request(ua=ua))
            assert result == {
                'vendor': 'Yealink',
                'model': model,
                'version': version,
                'mac': '80:5e:0c:12:34:56',
            }

    def test_http_ua_extractor_when_no_info(self):
        assert self.http_info_extractor._extract_from_ua('') is None

    @patch('plugins.wazo_yealink.v88.common.defer')
    def test_extract(self, mocked_defer):
        self.http_info_extractor.extract(
            self._mock_request(b'Yealink W80B 103.88.0.25 80:5e:c0:d5:7d:72'),
            None,
        )
        mocked_defer.succeed.assert_called_with(
            {
                'mac': '80:5e:c0:d5:7d:72',
                'version': '103.88.0.25',
                'vendor': 'Yealink',
                'model': 'W80B',
            }
        )

    def test_http_extractor_when_no_ua_extracts_mac_from_path(self):
        macs_from_paths = {
            b'/001565123456.cfg': '00:15:65:12:34:56',
            b'/e434d7123456.cfg': 'e4:34:d7:12:34:56',
            b'/805ec0123456.cfg': '80:5e:c0:12:34:56',
            b'/805e0c123456.cfg': '80:5e:0c:12:34:56',
            b'/249ad8123456.cfg': '24:9a:d8:12:34:56',
        }

        for path, mac in macs_from_paths.items():
            result = self.http_info_extractor._do_extract(self._mock_request(path=path))
            if result is None:
                raise Exception(path, mac)
            assert {'vendor': 'Yealink', 'mac': mac}.items() <= result.items()

    @patch('plugins.wazo_yealink.v88.common.logger')
    def test_invalid_mac(self, mocked_logger):
        self.http_info_extractor._extract_from_ua(
            'Yealink W80B 103.88.0.25 00:15:6525ef16a7c'
        )
        message, mac, exception = mocked_logger.warning.call_args[0]
        assert message == 'Could not normalize MAC address "%s": %s'
        assert mac == '00:15:6525ef16a7c'
        assert isinstance(exception, ValueError)
        assert str(exception) == 'invalid MAC string'

        mocked_logger.reset_mock()
        request = MagicMock()
        request.path = b'/e434d7jabd'
        self.http_info_extractor._extract_from_path(request)
        message, mac, exception = mocked_logger.warning.call_args[0]
        assert message == 'Could not normalize MAC address "%s": %s'
        assert mac == b'e434d7'
        assert isinstance(exception, ValueError)
        assert str(exception) == 'invalid MAC string'


class TestPluginAssociation:
    def test_plugin_association_when_all_info_match(self, v88_entry):
        plugin_associator = BaseYealinkPgAssociator(v88_entry.MODEL_INFO)
        for model, info in v88_entry.MODEL_INFO.items():
            support = plugin_associator._do_associate('Yealink', model, info['version'])
            assert support == DeviceSupport.EXACT

    def test_plugin_association_when_only_vendor_and_model_match(self, v88_entry):
        plugin_associator = BaseYealinkPgAssociator(v88_entry.MODEL_INFO)
        for model in v88_entry.MODEL_INFO:
            support = plugin_associator._do_associate('Yealink', model, None)
            assert support == DeviceSupport.COMPLETE

    def test_plugin_association_when_only_vendor_matches(self, v88_entry):
        plugin_associator = BaseYealinkPgAssociator(v88_entry.MODEL_INFO)
        support = plugin_associator._do_associate('Yealink', None, None)
        assert support == DeviceSupport.PROBABLE

    def test_plugin_association_when_nothing_matches(self, v88_entry):
        plugin_associator = BaseYealinkPgAssociator(v88_entry.MODEL_INFO)
        support = plugin_associator._do_associate(
            'DoesNotMatch', 'NothingPhone', '1.2.3'
        )
        assert support == DeviceSupport.IMPROBABLE

    def test_plugin_association_does_not_match_when_empty_strings(self, v88_entry):
        plugin_associator = BaseYealinkPgAssociator(v88_entry.MODEL_INFO)
        assert plugin_associator._do_associate('', '', '') == DeviceSupport.IMPROBABLE


class TestPlugin:
    @patch('plugins.wazo_yealink.v88.common.FetchfwPluginHelper')
    def test_init(self, fetch_fw, v88_entry):
        fetch_fw.return_value.services.return_value = sentinel.fetchfw_services
        fetch_fw.new_downloaders.return_value = sentinel.fetchfw_downloaders
        plugin = v88_entry.YealinkPlugin(
            MagicMock(), 'test_dir', MagicMock(), MagicMock()
        )
        assert plugin.services == sentinel.fetchfw_services
        fetch_fw.assert_called_once_with('test_dir', sentinel.fetchfw_downloaders)

    def test_configure(self, v88_plugin):
        device = {
            'vendor': 'Yealink',
            'model': 'W80B',
            'version': '103.88.0.25',
            'mac': '80:5e:c0:d5:7d:72',
        }
        raw_config = {
            'http_port': '80',
            'locale': 'en_US',
            'sip_proxy_ip': '1.1.1.1',
            'sip_lines': {'1': {'number': '5888'}},
            'http_base_url': 'http://localhost:8667',
        }
        v88_plugin._tpl_helper.get_dev_template.return_value = 'template'
        v88_plugin.configure(device, raw_config)
        v88_plugin._tpl_helper.get_dev_template.assert_called_with(
            '805ec0d57d72.cfg', device
        )
        v88_plugin._tpl_helper.dump.assert_called_with(
            'template', raw_config, 'test_dir/var/tftpboot/805ec0d57d72.cfg', 'UTF-8'
        )

    @patch('os.remove')
    def test_deconfigure(self, mocked_remove, v88_plugin):
        v88_plugin.deconfigure({'mac': '80:5e:c0:d5:7d:72'})
        mocked_remove.assert_called_with('test_dir/var/tftpboot/805ec0d57d72.cfg')

    @patch('plugins.wazo_yealink.v88.common.logger')
    def test_deconfigure_no_file(self, mocked_logger, v88_plugin):
        v88_plugin.deconfigure({'mac': '00:00:00:00:00:00'})
        message, exception = mocked_logger.info.call_args[0]
        assert message == 'error while removing file: %s'
        assert isinstance(exception, FileNotFoundError)

    @patch('plugins.wazo_yealink.v88.common.synchronize')
    def test_synchronize(self, provd_synchronize, v88_plugin):
        device = {'mac': '80:5e:c0:d5:7d:72'}
        v88_plugin.synchronize(device, {})
        provd_synchronize.standard_sip_synchronize.assert_called_with(device)

    def test_get_remote_state_trigger_filename(self, v88_plugin):
        assert v88_plugin.get_remote_state_trigger_filename({}) is None
        assert (
            v88_plugin.get_remote_state_trigger_filename({'mac': '80:5e:c0:d5:7d:72'})
            == '805ec0d57d72.cfg'
        )

    def test_sensitive_file(self, v88_plugin):
        assert v88_plugin.is_sensitive_filename('patate') is False
        assert v88_plugin.is_sensitive_filename('805ec0d57d72.cfg') is True

    def test_add_country_and_lang(self, v88_plugin):
        raw_config = {'locale': 'en_US'}
        v88_plugin._add_country_and_lang(raw_config)
        assert raw_config['XX_country'] == 'United States'
        assert raw_config['XX_lang'] == 'English'
        assert raw_config['XX_handset_lang'] == '0'
        raw_config = {'locale': 'ja_JP'}
        v88_plugin._add_country_and_lang(raw_config)
        assert raw_config == {'locale': 'ja_JP'}

    def test_checks(self, v88_plugin):
        with pytest.raises(RawConfigError):
            v88_plugin._check_config({})

        with pytest.raises(Exception):
            v88_plugin._check_device({})

    @patch('plugins.wazo_yealink.v88.common.plugins')
    def test_phonebook_url(self, provd_plugins, v88_plugin):
        raw_config = {'config_version': 1}
        v88_plugin._add_xivo_phonebook_url(raw_config)
        provd_plugins.add_xivo_phonebook_url.assert_called_with(
            raw_config,
            'yealink',
            entry_point='lookup',
            qs_suffix='term=#SEARCH',
        )

    def test_sip_lines(self, v88_plugin):
        raw_config: dict[str, Any] = {
            'sip_dtmf_mode': 'SIP-INFO',
            'exten_voicemail': '*98',
            'sip_proxy_ip': '1.1.1.1',
            'sip_proxy_port': '5080',
            'XX_templates': {('1.1.1.1', '5080'): {'id': 5}},
            'sip_lines': {
                '1': {
                    'number': '5888',
                }
            },
        }
        v88_plugin._add_xx_sip_lines({'model': 'patate'}, raw_config)
        assert raw_config['sip_lines'] == raw_config['XX_sip_lines']

        v88_plugin._update_sip_lines(raw_config)
        v88_plugin._add_xx_sip_lines({'model': 'W70B'}, raw_config)
        lines = raw_config['XX_sip_lines']
        assert list(lines) == [str(line_no) for line_no in range(1, 11)]
        assert lines.pop('1') == {
            'number': '5888',
            'XX_line_no': 1,
            'XX_dtmf_type': '2',
            'voicemail': '*98',
            'proxy_ip': '1.1.1.1',
            'proxy_port': '5080',
            'XX_template_id': 5,
        }
        assert not any(lines.values())

    def test_every_model_has_its_number_of_lines(self, v88_entry, v88_plugin):
        assert set(v88_plugin._NB_SIP_ACCOUNTS) == set(v88_entry.MODEL_INFO)

    def test_firmware_url(self, v88_entry, v88_plugin):
        raw_config: dict[str, Any] = {}
        v88_plugin._add_firmware_url({'model': 'W80DM'}, raw_config)
        assert raw_config == {
            'XX_fw_filename': '$PN-103.88.0.25.rom',
            'XX_handsets_fw': v88_entry.HANDSETS_FW,
        }

        raw_config = {}
        v88_plugin._add_firmware_url({'model': 'T31G'}, raw_config)
        v88_plugin._add_firmware_url({}, raw_config)
        assert raw_config == {}

    @patch('plugins.wazo_yealink.v88.common.logger')
    def test_timezones(self, mocked_logger, v88_plugin):
        # America/Montreal
        # DST Start: Sunday March 9 2025 02:00  (W2.7)
        # DST Stop: Sunday November 2 2025 02:00 (W1.7)
        raw_config = {'timezone': 'America/Montreal'}
        v88_plugin._add_timezone(raw_config)
        assert raw_config['XX_timezone'] == dedent(
            """\
            local_time.time_zone = -5
            local_time.summer_time = 1
            local_time.dst_time_type = 1
            local_time.start_time = 3/2/7/2
            local_time.end_time = 11/1/7/2
            local_time.offset_time = 60"""
        )
        # No DST
        raw_config = {'timezone': 'America/Regina'}
        v88_plugin._add_timezone(raw_config)
        assert raw_config['XX_timezone'] == dedent(
            """\
            local_time.time_zone = -6
            local_time.summer_time = 0"""
        )
        # Europe/Bucharest
        # DST Start: Sunday March 30 2025 03:00 (W5.7)
        # DST Stop: Sunday October 26 04:00 (W4.7)
        raw_config = {'timezone': 'Europe/Bucharest'}
        v88_plugin._add_timezone(raw_config)
        assert raw_config['XX_timezone'] == dedent(
            """\
            local_time.time_zone = +2
            local_time.summer_time = 1
            local_time.dst_time_type = 1
            local_time.start_time = 3/5/7/3
            local_time.end_time = 10/4/7/4
            local_time.offset_time = 60"""
        )
        v88_plugin._add_timezone({'timezone': 'Doesnt/Exist'})
        message, exception = mocked_logger.warning.call_args[0]
        assert message == 'Unknown timezone: %s'
        assert isinstance(exception, TimezoneNotFoundError)
