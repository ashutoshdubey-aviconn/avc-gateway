"""This is for testing on local machine only disable this before production upload"""

# MQTT_HOST = "localhost"
# MQTT_PORT = 1883
import random

# """ Enable this for production only purpose"""
SERVER_API_URL = "https://asem.aviconncorp.com/api/v1/recovery/upload/"
ODROID_API_URL = "http://127.0.0.1:8000/api/sync/recovery/data/"
MQTT_PORT = 5003
MQTT_HOST = "127.0.0.1"
SYNC_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/sync/consumption/state"
RECOVERY_TOPIC = "/Acclivate/iOmniControl/127/avc_GGNFC3Basement_Hasanpur_000127_1/in/recovery/hourlyConsumption"


""" This is for local web host only """
"""This server api url is for testing the local machine code for dummy api calls"""
# SERVER_API_URL = "https://eodd9c3p6px9e2z.m.pipedream.net"
# ODROID_API_URL = "http://127.0.0.1:8000/api/sync/recovery/data/"
# SERVER_API_URL = "http://0.0.0.0:8000/api/v1/recovery/upload/"
# SYNC_TOPIC = '/Acclivate/iOmniControl/36/avc_myntraWHTM_binola_000036_3/in/sync/consumption/state'
# RECOVERY_TOPIC = '/Acclivate/iOmniControl/36/avc_myntraWHTM_binola_000036_3/in/recovery/hourlyConsumption/state'
