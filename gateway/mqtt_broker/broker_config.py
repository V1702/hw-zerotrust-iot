"""MQTT broker configuration and client factory."""
import paho.mqtt.client as mqtt
from loguru import logger


def create_client(client_id: str, broker_host: str = "localhost",
                  broker_port: int = 1883) -> mqtt.Client:
    client = mqtt.Client(client_id=client_id)

    def on_connect(c, userdata, flags, rc):
        logger.info(f"MQTT connected: rc={rc} broker={broker_host}:{broker_port}")

    def on_disconnect(c, userdata, rc):
        logger.warning(f"MQTT disconnected: rc={rc}")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    return client
