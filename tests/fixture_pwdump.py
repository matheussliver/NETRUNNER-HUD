"""A trimmed `pw-dump` capture from the laptop (two sinks, HDMI is the default)."""
import json

HDMI = "alsa_output.pci-0000_03_00.1.hdmi-stereo"
ANALOG = "alsa_output.pci-0000_03_00.6.analog-stereo"


def dump(default=HDMI, hdmi_id=52, analog_id=33):
    return json.dumps([
        {"id": 0, "type": "PipeWire:Interface:Core", "info": {"props": {}}},
        {"id": hdmi_id, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Audio/Sink", "node.name": HDMI,
            "node.description": "Renoir Radeon High Definition Audio Controller Digital Stereo (HDMI)"}}},
        {"id": analog_id, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Audio/Sink", "node.name": ANALOG,
            "node.description": "Family 17h/19h HD Audio Controller Analog Stereo"}}},
        {"id": 76, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Stream/Output/Audio", "node.name": "Firefox"}}},
        {"id": 40, "type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Audio/Source", "node.name": "alsa_input.pci-0000_03_00.6.analog-stereo"}}},
        {"id": 30, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"}, "metadata": [
            {"subject": 0, "key": "default.audio.sink", "type": "Spa:String:JSON", "value": {"name": default}},
            {"subject": 0, "key": "default.audio.source", "type": "Spa:String:JSON",
             "value": {"name": "alsa_input.pci-0000_03_00.6.analog-stereo"}}]},
    ])
