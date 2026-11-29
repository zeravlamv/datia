from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("datia", "0058_user_empresa_permission_table"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="globalconfig",
            options={
                "verbose_name": "Conexión SQL Server",
                "verbose_name_plural": "Conexión SQL Server",
            },
        ),
    ]
