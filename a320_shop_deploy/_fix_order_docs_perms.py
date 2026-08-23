import paramiko

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect("217.160.54.240", 22, "root", "0tVBsArHqgvvafn", timeout=40, allow_agent=False, look_for_keys=False)
cmd = r"""
set -e
systemctl show a320-pedestal-shop -p User -p Group
ps aux | grep -E 'gunicorn|a320-pedestal' | grep -v grep | head -8
namei -l /var/www/a320-pedestal-shop/order_docs
chown -R www-data:www-data /var/www/a320-pedestal-shop/order_docs /var/www/a320-pedestal-shop/print_output
chmod 775 /var/www/a320-pedestal-shop/order_docs
find /var/www/a320-pedestal-shop/order_docs -type f -exec chown www-data:www-data {} \;
find /var/www/a320-pedestal-shop/order_docs -type f -exec chmod 664 {} \;
sudo -u www-data bash -lc 'printf test > /var/www/a320-pedestal-shop/order_docs/.w; rm /var/www/a320-pedestal-shop/order_docs/.w; echo WRITE_OK'
"""
_, o, e = c.exec_command(cmd, timeout=90)
print(o.read().decode())
print(e.read().decode()[:1000])
c.close()
