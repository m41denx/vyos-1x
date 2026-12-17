# Copyright VyOS maintainers and contributors <maintainers@vyos.io>
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License version 2 or later as
# published by the Free Software Foundation.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from sys import exit

from vyos.config import Config
from vyos.configdep import call_dependents
from vyos.configdep import set_dependents
from vyos.configdict import get_interface_dict
from vyos.configdict import is_node_changed
from vyos.configdict import is_vrf_changed
from vyos.configverify import verify_address
from vyos.configverify import verify_bond_bridge_member
from vyos.configverify import verify_bridge_delete
from vyos.configverify import verify_interface_exists
from vyos.configverify import verify_mirror_redirect
from vyos.configverify import verify_mtu_ipv6
from vyos.configverify import verify_vrf
from vyos.ifconfig import BondIf
from vyos.ifconfig import EoIPIf
from vyos.template import is_ipv4
from vyos.template import is_ipv6
from vyos.utils.network import interface_exists
from vyos import ConfigError

from vyos import airbag
airbag.enable()


def _family_changed(conf, path):
    old = conf.return_effective_value(path)
    new = conf.return_value(path)
    if not old or not new:
        return False
    return is_ipv6(old) != is_ipv6(new)


def get_config(config=None):
    """
    Retrieve CLI config as dictionary. Dictionary can never be empty, as at least the
    interface name will be added or a deleted flag.
    """
    if config:
        conf = config
    else:
        conf = Config()
    base = ['interfaces', 'eoip']
    ifname, eoip = get_interface_dict(conf, base)

    # Switching IPv4 <-> IPv6 changes the underlying kernel module (eoip vs eoipv6),
    # which requires recreating the netdev. All other tunnel parameter edits can be
    # applied in-place via `eoip change` without knocking the interface out of a bond.
    if (
        _family_changed(conf, base + [ifname, 'source-address'])
        or _family_changed(conf, base + [ifname, 'remote'])
    ):
        eoip.update({'rebuild_required': {}})
    else:
        for cli_option in [
            'source-address',
            'remote',
            'source-interface',
            'tunnel-id',
            'keepalive',
            'parameters',
        ]:
            if is_node_changed(conf, base + [ifname, cli_option]):
                eoip.update({'change_required': {}})
                break

    if 'static_arp' in eoip:
        set_dependents('static_arp', conf)

    if is_vrf_changed(conf, ifname):
        set_dependents('firewall', conf)

    return eoip


def verify(eoip):
    if 'deleted' in eoip:
        verify_bridge_delete(eoip)
        if 'is_bond_member' in eoip:
            ifname = eoip['ifname']
            bond_name = next(iter(eoip['is_bond_member']))
            raise ConfigError(
                f'Interface "{ifname}" cannot be deleted as it is a member of bond "{bond_name}"!'
            )
        return None

    verify_mtu_ipv6(eoip)
    verify_address(eoip)
    verify_vrf(eoip)
    verify_bond_bridge_member(eoip)
    verify_mirror_redirect(eoip)

    if 'source_address' not in eoip:
        raise ConfigError('Source address must be configured for EoIP tunnel')

    if 'remote' not in eoip:
        raise ConfigError('Remote address must be configured for EoIP tunnel')

    if 'tunnel_id' not in eoip:
        raise ConfigError('Tunnel ID must be configured for EoIP tunnel')

    src = eoip['source_address']
    remote = eoip['remote']
    if (is_ipv4(src) and is_ipv6(remote)) or (is_ipv6(src) and is_ipv4(remote)):
        raise ConfigError('Source address and remote address must use the same IP address family')

    tid = int(eoip['tunnel_id'])
    if is_ipv6(src) and tid > 4095:
        raise ConfigError('EoIPv6 tunnel-id must be between 0 and 4095')

    if 'source_interface' in eoip:
        verify_interface_exists(eoip, eoip['source_interface'])

    if 'keepalive' in eoip and 'interval' not in eoip['keepalive']:
        raise ConfigError('Keepalive interval must be configured when setting keepalive options')

    return None


def generate(eoip):
    return None


def apply(eoip):
    ifname = eoip['ifname']
    exists = interface_exists(ifname)

    if 'deleted' in eoip:
        if exists:
            e = EoIPIf(**eoip)
            e.remove()
        call_dependents()
        return None

    rebuilt = False
    if 'rebuild_required' in eoip and exists:
        e = EoIPIf(**eoip)
        e.remove()
        exists = False
        rebuilt = True

    e = EoIPIf(**eoip)
    if exists and 'change_required' in eoip:
        e.change_tunnel()
    e.update(eoip)

    if rebuilt and 'is_bond_member' in eoip:
        bond_if = next(iter(eoip['is_bond_member']))
        if interface_exists(bond_if):
            BondIf(bond_if).add_port(ifname)
            e.set_admin_state('down' if 'disable' in eoip else 'up')

    call_dependents()
    return None


if __name__ == '__main__':
    try:
        c = get_config()
        verify(c)
        generate(c)
        apply(c)
    except ConfigError as e:
        print(e)
        exit(1)
