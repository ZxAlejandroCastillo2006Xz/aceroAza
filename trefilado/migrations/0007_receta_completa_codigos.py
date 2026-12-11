import math

import django.core.validators
from django.db import migrations, models


def completar_recetas(apps, schema_editor):
    """Recetas existentes: código R01, R02…; ángulo ideal = punto medio; rendimiento teórico de la palanquilla."""
    Receta = apps.get_model("trefilado", "Receta")
    for r in Receta.objects.order_by("id"):
        r.codigo = f"R{r.id:02d}"
        r.angulo_ideal = round((r.limite_min + r.limite_max) / 2, 2)
        d = float(r.espesor_mm or 0)
        r.rendimiento_palanquilla_m = round(12.0 * 0.13 ** 2 / (math.pi * (d / 2000) ** 2)) if d > 0 else None
        r.save(update_fields=["codigo", "angulo_ideal", "rendimiento_palanquilla_m"])


class Migration(migrations.Migration):
    dependencies = [("trefilado", "0006_capturas")]

    operations = [
        migrations.AddField("receta", "codigo", models.CharField("código", max_length=10, null=True)),
        migrations.AddField("receta", "angulo_ideal", models.FloatField(
            "ángulo ideal de salida (°)", null=True, blank=True,
            help_text="Debe estar entre los límites. Si se deja vacío se usa el punto medio.")),
        migrations.AddField("receta", "rendimiento_palanquilla_m", models.PositiveIntegerField(
            "rendimiento de la palanquilla (m de alambrón)", null=True, blank=True,
            help_text="Metros de alambrón por palanquilla de 12 m y 130×130 mm. Si se deja vacío se calcula el valor teórico.")),
        migrations.RunPython(completar_recetas, migrations.RunPython.noop),
        migrations.AlterField("receta", "codigo", models.CharField(
            "código", max_length=10, unique=True, blank=True,
            help_text="Código corto que aparece en el código del lote (2 a 10 letras mayúsculas o dígitos). "
                      "Vacío = se genera con el espesor y el acero, p. ej. 5,5 mm SAE 1008 -> R55S1008.")),
        migrations.AlterField("receta", "espesor_mm", models.DecimalField(
            "espesor del alambrón (mm)", max_digits=5, decimal_places=2,
            validators=[django.core.validators.MinValueValidator(0.5)])),
        migrations.AlterField("receta", "materialidad", models.CharField(
            "tipo de acero", max_length=100, help_text="Calidad del acero, p. ej. SAE 1008.")),
        migrations.AlterField("lote", "id_lote", models.CharField(
            "código de lote", max_length=50, unique=True, blank=True,
            help_text="Déjalo vacío para generarlo: AAAAMMDD-<código receta>-NN.")),
    ]
