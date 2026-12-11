"""Modbus meter reader (pymodbus.service), now kept in git.

Reads every meter in newopenhab.csv over RS485 each poll_time seconds and
publishes each register in newwaveitems.csv to the local broker:
    <TOPIC_PREFIX>/<topic>/localstate     (QoS 1)
as the field script did. Changes from the field script:

* Bus per meter: the UsbPort column says which converter a meter is on.
    AUTO          first /dev/ttyACM* or /dev/ttyUSB* (field behaviour)
    BUS1, BUS2    /dev/rs485-bus1, /dev/rs485-bus2 (fixed names by USB socket,
                  udev rule 99-gateway-rs485.rules, sudo gateway-rs485 learn)
    /dev/...      that device
  A missing converter skips its meters and is logged; the board is never
  rebooted for it (findDoubleUSBPorts.py did).
* The topic prefix comes from meter.conf next to this script
  (TOPIC_PREFIX=/asem/aviconn/<site>/<gateway>/out), not from the code.

Runs in /home/odroid/pymodbus/venv (pymodbus 2.5, paho-mqtt 1.x).
"""

import csv
import glob
import os
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
MQTT_HOST, MQTT_PORT = "127.0.0.1", 5003


def log(*parts):
    print("{} : {}".format(datetime.now(), " ".join(str(p) for p in parts)), flush=True)


def read_conf(path=None):
    conf = {}
    with open(path or os.path.join(HERE, "meter.conf")) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip()
    if not conf.get("TOPIC_PREFIX", "").startswith("/asem/aviconn/"):
        raise SystemExit("meter.conf: TOPIC_PREFIX=/asem/aviconn/<site>/<gateway>/out is missing")
    conf["TOPIC_PREFIX"] = conf["TOPIC_PREFIX"].rstrip("/")
    return conf


def read_meters(path="newopenhab.csv"):
    meters = []
    with open(path) as f:
        rows = csv.reader(f, delimiter="|")
        next(rows)
        poll_time = int(next(rows)[1])
        for row in rows:
            if not row:
                break
            meters.append(
                {
                    "meter_name": row[0].strip(),
                    "port": row[1].strip(),
                    "baud_rate": int(row[2]),
                    "byte_size": int(row[3]),
                    "parity": row[4],
                    "stop_bits": int(row[5]),
                    "method": row[6],
                    "timeout": int(row[7]),
                    "register_type": row[8],
                    "data_type": row[9],
                    "starting_address": int(row[10]),
                    "length": int(row[11]),
                    "slave_id": int(row[12]),
                    "password": row[13],
                    "pwdEnable": int(row[14]),
                }
            )
    return poll_time, meters


def read_items(path="newwaveitems.csv"):
    items = []
    with open(path) as f:
        rows = csv.reader(f, delimiter="|")
        next(rows)
        for row in rows:
            if not row:
                break
            items.append(
                {
                    "meter_name1": row[0].strip(),
                    "topic": row[1].strip(),
                    "register": int(row[2]),
                    "byte_order": row[3],
                    "word_order": row[4],
                }
            )
    return items


def resolve_port(name):
    """Device for a UsbPort value, or None if that converter is not plugged in."""
    name = (name or "AUTO").strip()
    if name.upper() in ("", "AUTO"):
        ports = sorted(glob.glob("/dev/ttyACM*")) or sorted(glob.glob("/dev/ttyUSB*"))
        return ports[0] if ports else None
    if name.upper().startswith("BUS"):
        dev = "/dev/rs485-" + name.lower()
    else:
        dev = name
    return dev if os.path.exists(dev) else None


class Reader:
    def __init__(self, meters, items, publish, client_cls, decoder, endian):
        self.meters, self.items, self.publish = meters, items, publish
        self.client_cls, self.decoder, self.endian = client_cls, decoder, endian
        self.missing = set()

    def cycle(self):
        log("cycle start")
        start = time.time()
        for m in self.meters:
            port = resolve_port(m["port"])
            if port is None:
                if m["port"] not in self.missing:
                    log("{}: converter {} not found; meter skipped until it is back".format(m["meter_name"], m["port"]))
                    self.missing.add(m["port"])
                continue
            if m["port"] in self.missing:
                log("converter {} is back on {}".format(m["port"], port))
                self.missing.discard(m["port"])
            self.read_meter(m, port)
        log("cycle end, {:.1f} s".format(time.time() - start))

    def read_meter(self, m, port):
        client = None
        try:
            client = self.client_cls(
                method=m["method"],
                port=port,
                baudrate=m["baud_rate"],
                parity=m["parity"],
                timeout=m["timeout"],
                stopbits=m["stop_bits"],
                bytesize=m["byte_size"],
                retries=3,
                retry_on_empty=True,
            )
            if not client.connect():
                log("{} is NOT_CONNECTED on portId {}".format(m["meter_name"], port))
                return
            time.sleep(0.2)
            if m["register_type"] != "holding":
                log("{}: register type {} not supported".format(m["meter_name"], m["register_type"]))
                return
            data = client.read_holding_registers(
                address=m["starting_address"],
                count=m["length"],
                unit=m["slave_id"],
                password=m["password"],
                pwdEnable=m["pwdEnable"],
            )
            if data is None or (hasattr(data, "isError") and data.isError()) or not hasattr(data, "registers"):
                log("No valid response from {}".format(m["meter_name"]))
                return
            for item in self.items:
                if item["meter_name1"] != m["meter_name"]:
                    continue
                at = item["register"] * 2
                regs = data.registers[at : at + 2]
                if len(regs) < 2:
                    log("Invalid register length for {}".format(item["topic"]))
                    continue
                dec = self.decoder.fromRegisters(regs, self.endian.Big, self.endian.Big)
                value = float(dec.decode_32bit_float()) if m["data_type"] == "float32" else dec.decode_32bit_int()
                log("Value of {} is : {}".format(item["topic"], value))
                self.publish(item["topic"], value if "e" not in str(value) else "Disconnected")
            log("{} has been Connected".format(m["meter_name"]))
        except Exception as err:
            log("{} has been Disconnected on portId {}: {!r}".format(m["meter_name"], port, err))
        finally:
            try:
                client.close()
            except Exception:
                pass


def main():
    import paho.mqtt.client as mqtt
    from pymodbus.client.sync import ModbusSerialClient
    from pymodbus.constants import Endian
    from pymodbus.payload import BinaryPayloadDecoder

    conf = read_conf()
    poll_time, meters = read_meters()
    items = read_items()
    log(
        "{} meters, {} items, poll {} s, buses {}".format(
            len(meters), len(items), poll_time, sorted(set(m["port"] for m in meters))
        )
    )

    client = mqtt.Client()
    client.reconnect_delay_set(1, 60)
    client.connect_async(MQTT_HOST, MQTT_PORT, 60)
    client.loop_start()

    def publish(topic, value):
        client.publish("{}/{}/localstate".format(conf["TOPIC_PREFIX"], topic), str(value), qos=1)

    reader = Reader(meters, items, publish, ModbusSerialClient, BinaryPayloadDecoder, Endian)
    while True:
        time.sleep(poll_time)
        reader.cycle()


if __name__ == "__main__":
    sys.exit(main())
