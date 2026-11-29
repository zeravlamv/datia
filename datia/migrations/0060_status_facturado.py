from django.db import migrations


def aplicar(apps, schema_editor):
    from datia.services.status_facturado import _TABLAS, _alias_con_tabla, activar_campos, asegurar_columna

    alias = schema_editor.connection.alias
    for _origen, tabla in _TABLAS:
        if alias in _alias_con_tabla(tabla):
            asegurar_columna(tabla, alias)
    activar_campos()


class Migration(migrations.Migration):

    dependencies = [
        ('datia', '0059_globalconfig_verbose_name'),
    ]

    operations = [
        migrations.RunPython(aplicar, migrations.RunPython.noop),
    ]
