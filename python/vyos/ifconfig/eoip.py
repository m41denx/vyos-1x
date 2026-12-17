# Copyright VyOS maintainers and contributors <maintainers@vyos.io>
#
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2.1 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library.  If not, see <http://www.gnu.org/licenses/>.

import socket

from vyos.ifconfig import Interface
from vyos.template import is_ipv6
from vyos.utils.dict import dict_search
from vyos.utils.process import call


@Interface.register
class EoIPIf(Interface):
    """
    EoIP / EoIPv6: MikroTik RouterOS-compatible Ethernet over IP tunnel
    backed by the out-of-tree eoip / eoipv6 kernel modules (bbonev/eoip).
    """
    definition = {
        **Interface.definition,
        **{
            'section': 'eoip',
            'prefixes': ['eoip', ],
            'bondable': True,
            'broadcast': True,
            'bridgeable': True,
        }
    }

    def _is_ipv6_tunnel(self) -> bool:
        for key in ('source_address', 'remote'):
            addr = self.config.get(key)
            if addr and is_ipv6(addr):
                return True
        return False

    def _eoip_args(self) -> list[str]:
        args = ['name', self.ifname, 'tunnel-id', str(self.config['tunnel_id'])]

        if src := self.config.get('source_address'):
            args += ['local', str(src)]
        if remote := self.config.get('remote'):
            args += ['remote', str(remote)]
        if src_if := self.config.get('source_interface'):
            args += ['link', str(socket.if_nametoindex(src_if))]

        ttl = dict_search('parameters.ip.ttl', self.config)
        if ttl is not None and str(ttl) != '0':
            args += ['ttl', str(ttl)]

        tos = dict_search('parameters.ip.tos', self.config)
        if tos is not None and str(tos) != 'inherit':
            args += ['tos', str(tos)]

        ka_interval = dict_search('keepalive.interval', self.config)
        if ka_interval is not None:
            ka_retries = dict_search('keepalive.retries', self.config)
            if ka_retries is None:
                ka_retries = '10'
            args += ['keepalive', f'{ka_interval},{ka_retries}']
        else:
            args += ['keepalive', 'none']

        return args

    def _ensure_module(self):
        mod = 'eoipv6' if self._is_ipv6_tunnel() else 'eoip'
        call(f'modprobe {mod}')

    def _create(self):
        self._ensure_module()
        self._cmdl(['/usr/sbin/eoip', 'add'] + self._eoip_args())
        # Interface is always A/D down initially; Interface.update() brings it up
        self.set_admin_state('down')

    def change_tunnel(self):
        """Update EoIP tunnel attributes in-place without recreating the netdev."""
        self._ensure_module()
        self._cmdl(['/usr/sbin/eoip', 'change'] + self._eoip_args())
