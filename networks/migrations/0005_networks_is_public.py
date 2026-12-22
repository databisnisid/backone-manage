from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("networks", "0004_networks_dns_domain_networks_dns_servers"),
    ]

    operations = [
        migrations.AddField(
            model_name="networks",
            name="is_public",
            field=models.BooleanField(
                default=False,
                help_text="Anyone holding the network ID can join",
                verbose_name="Public network",
            ),
        ),
    ]
