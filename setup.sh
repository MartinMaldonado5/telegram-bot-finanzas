#!/bin/bash
set -e

echo "=== 1. Configurando Swap de 4GB ==="
if [ ! -f /swapfile ]; then
    sudo fallocate -l 4G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
    echo "Swap configurado con éxito."
else
    echo "El archivo Swap ya existe."
fi

echo "=== 2. Actualizando paquetes del sistema e instalando dependencias ==="
export DEBIAN_FRONTEND=noninteractive
sudo apt-get update -y
sudo apt-get upgrade -y

echo "=== 3. Instalando XFCE4 y LightDM (Interfaz Gráfica Ligera) ==="
sudo apt-get install -y xfce4 xfce4-goodies lightdm

echo "=== 4. Descargando e instalando Google Chrome ==="
wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
sudo apt-get install -y ./google-chrome-stable_current_amd64.deb
rm google-chrome-stable_current_amd64.deb

echo "=== 5. Descargando e instalando Chrome Remote Desktop ==="
wget -q https://dl.google.com/linux/direct/chrome-remote-desktop_current_amd64.deb
sudo apt-get install -y ./chrome-remote-desktop_current_amd64.deb
rm chrome-remote-desktop_current_amd64.deb

echo "=== 6. Configurando XFCE como sesión predeterminada ==="
sudo bash -c 'echo "exec /usr/bin/xfce4-session" > /etc/chrome-remote-desktop-session'

echo "=== 7. Añadiendo usuario actual al grupo de Chrome Remote Desktop ==="
sudo usermod -a -G chrome-remote-desktop $USER

echo "=== INSTALACIÓN COMPLETA ==="
echo "El servidor está listo para ser vinculado a tu cuenta de Chrome Remote Desktop."
