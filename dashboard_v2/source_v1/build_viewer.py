from pathlib import Path
r=Path(__file__).resolve().parent
(r/'QUANT_Market_Behavior_V1_Visor.html').write_text((r/'viewer_template.html').read_text().replace('__DATA__',(r/'results/viewer_data.json').read_text().replace('</','<\\/')))
