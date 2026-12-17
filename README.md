# Retro Meter

A retro desktop clock and hardware monitor for Linux. It shows the time on a seven-segment display, with gauges for CPU, GPU and RAM.

![Retro Meter with VU needle gauges](docs/assets/vu.png)

## Install

1. Download [retro-meter_1.3.0_all.deb](docs/downloads/retro-meter_1.3.0_all.deb).
2. Double-click it and choose Install, or run this in the folder that holds it:

   ```sh
   sudo apt install ./retro-meter_1.3.0_all.deb
   ```

3. Open **Retro Meter** from the application menu. It also starts when you log in; you can turn that off in its settings.

It is made for Debian-based systems such as Linux Mint, Ubuntu and Kubuntu, and has been tested on Linux Mint.

## Use

- **Move it:** drag it anywhere on the desktop.
- **Change it:** click the gear for gauge style, colors, size, 12- or 24-hour time, and Celsius or Fahrenheit.
- **Close it:** right-click it.

Settings are saved in `~/.config/retro-meter/settings.ini`.

## Readings

Temperatures come from the sensors Linux can see. "NO SENSOR" means your hardware or its driver does not report that temperature, which is common for RAM. GPU readings work with AMD cards and with NVIDIA cards that have `nvidia-smi` installed. Intel graphics may show no GPU reading.

## Build from source

The program is `package/usr/lib/retro-meter/Retro-Meter.py`. Run `./build.sh` to make the .deb in `dist/`.

## Remove

```sh
sudo apt remove retro-meter
```

## License

Copyright (C) 2026 Shawn M. Clarady. GPL-3.0; see [LICENSE](LICENSE). No warranty.
