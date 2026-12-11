"""Set this gateway's identity (customer, site, home gateway) without prompts.

    manage.py provision_gateway --customer-id 4 --site-id 189 \
        --site-name Office_Testing_Gtway --site-type 2 --location GGN \
        --hgw-id avc_..._1 --rssh-port 40224 --monitoring-port 40223 \
        --aisle-group 820:meter1:0 --aisle-group 821:meter2:0

``--aisle-group ID:NAME[:POWER_SOURCE]`` copies an aisle group with the
cloud's id (repeat for each one). Give POWER_SOURCE for metering sites
(site type 1), where each aisle group is a power source.

Values are copied from the cloud (read them with the server's fetch APIs);
this command never writes to the cloud. It only writes the local database,
and it is safe to run again with the same values.

The gateway's topics come from the first Site and HomeGatewayId row, so the
command refuses to run if a different site or gateway is already present,
unless --replace is given.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from wareApp.models import AisleGroup, HomeGatewayId, Site


def _aisle_group(value):
    parts = value.split(":")
    if len(parts) not in (2, 3) or not parts[0].isdigit() or not parts[1]:
        raise ValueError(value)
    power_source = int(parts[2]) if len(parts) == 3 and parts[2] != "" else None
    return int(parts[0]), parts[1], power_source


class Command(BaseCommand):
    help = "Provision this gateway's customer, site and home gateway id (local DB only)."

    def add_arguments(self, parser):
        parser.add_argument("--customer-id", type=int, required=True)
        parser.add_argument("--site-id", type=int, required=True)
        parser.add_argument("--site-name", required=True)
        parser.add_argument("--site-type", type=int, choices=[1, 2, 3], required=True)
        parser.add_argument("--location", default="")
        parser.add_argument("--hgw-id", required=True)
        parser.add_argument("--rssh-port", default="")
        parser.add_argument("--monitoring-port", default="")
        parser.add_argument(
            "--aisle-group",
            type=_aisle_group,
            action="append",
            default=[],
            metavar="ID:NAME[:POWER_SOURCE]",
        )
        parser.add_argument(
            "--replace",
            action="store_true",
            help="Delete any other site / home gateway rows first",
        )

    def handle(self, *args, **o):
        other_sites = Site.objects.exclude(id=o["site_id"])
        other_gws = HomeGatewayId.objects.exclude(hgw_id=o["hgw_id"])
        if (other_sites.exists() or other_gws.exists()) and not o["replace"]:
            raise CommandError(
                "Another site or home gateway is already provisioned here: "
                f"sites={list(other_sites.values_list('id', flat=True))} "
                f"gateways={list(other_gws.values_list('hgw_id', flat=True))}. "
                "Use --replace to remove them."
            )

        User = get_user_model()
        with transaction.atomic():
            replaced = o["replace"] and (other_sites.exists() or other_gws.exists())
            if o["replace"]:
                other_gws.delete()
                other_sites.delete()

            customer = User.objects.filter(id=o["customer_id"]).first()
            if customer is None:
                # Local placeholder for the cloud customer; no login on the gateway.
                customer = User(id=o["customer_id"], username=f"customer_{o['customer_id']}", UserType=4)
                customer.set_unusable_password()
                customer.save()

            site, _ = Site.objects.update_or_create(
                id=o["site_id"],
                defaults={
                    "customer": customer,
                    "site_name": o["site_name"],
                    "site_type": o["site_type"],
                    "location": o["location"],
                },
            )
            gw, _ = HomeGatewayId.objects.update_or_create(
                hgw_id=o["hgw_id"],
                defaults={
                    "connected_to": site,
                    "rssh_port": o["rssh_port"],
                    "monitoring_port": o["monitoring_port"],
                },
            )
            for ag_id, name, power_source in o["aisle_group"]:
                AisleGroup.objects.update_or_create(
                    id=ag_id,
                    defaults={
                        "site": site,
                        "aisle_grp_id": ag_id,
                        "aisleGroupName": name,
                        # Not a power source: the model default (0) with the flag off.
                        "power_source": power_source if power_source is not None else 0,
                        "is_this_power_source": power_source is not None,
                    },
                )

        self.stdout.write(
            f"Provisioned site {site.id} ({site.site_name}, type {site.site_type}) "
            f"with home gateway {gw.hgw_id} and {len(o['aisle_group'])} aisle group(s)"
        )
        if replaced:
            # Running services cache the old site/gateway id per process.
            self.stdout.write("Restart celery-worker (the MQTT service) to use the new identity.")
