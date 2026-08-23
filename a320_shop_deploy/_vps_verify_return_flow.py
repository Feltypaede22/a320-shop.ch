import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
cmd = r"""
mkdir -p /var/www/a320-pedestal-shop/static/uploads/returns
chown -R www-data:www-data /var/www/a320-pedestal-shop/static/uploads/returns
grep -c awaiting_return /var/www/a320-pedestal-shop/returns.py
grep -c admin_return_release_refund /var/www/a320-pedestal-shop/returns.py
grep -c deferred_refund /var/www/a320-pedestal-shop/app.py
grep -c return_photos /var/www/a320-pedestal-shop/templates/konto_retouren.html
ls -ld /var/www/a320-pedestal-shop/static/uploads/returns
"""
_, o, e = c.exec_command(cmd, timeout=30)
o.channel.recv_exit_status()
print(o.read().decode())
err = e.read().decode()
if err.strip():
    print("ERR", err[:300])
c.close()
