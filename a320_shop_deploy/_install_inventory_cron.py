import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(
    "217.160.54.240",
    22,
    "root",
    "0tVBsArHqgvvafn",
    timeout=40,
    allow_agent=False,
    look_for_keys=False,
)

# 1x pro Monat am 1. um 18:00 (falls inzwischen nichts geaendert wurde)
cron_line = (
    "0 18 1 * * cd /var/www/a320-pedestal-shop && "
    ".venv/bin/python3 /var/www/a320-pedestal-shop/inventory_monthly_pdf.py "
    ">> /var/www/a320-pedestal-shop/monatsberichte/cron.log 2>&1"
)
script = f"""
import subprocess
raw = subprocess.check_output('crontab -l 2>/dev/null || true', shell=True, text=True)
lines = [ln for ln in raw.splitlines() if 'inventory_monthly_pdf' not in ln and 'monatsberichte/cron.log' not in ln]
lines.append({cron_line!r})
text = '\\n'.join(lines).rstrip() + '\\n'
subprocess.run(['crontab', '-'], input=text, text=True, check=True)
print('installed')
print(subprocess.check_output('crontab -l', shell=True, text=True))
"""
sftp = c.open_sftp()
with sftp.file("/tmp/install_inv_cron.py", "w") as f:
    f.write(script)
sftp.close()
_, o, e = c.exec_command("python3 /tmp/install_inv_cron.py", timeout=30)
print(o.read().decode())
print(e.read().decode()[:400])
c.close()
