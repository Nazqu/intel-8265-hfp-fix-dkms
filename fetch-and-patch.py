#!/usr/bin/env python3
import os
import pathlib
import sys
import urllib.error
import urllib.request

krel = os.environ.get("kernelver") or (sys.argv[1] if len(sys.argv) > 1 else os.uname().release)
kver = ".".join(krel.split("-")[0].split(".")[:2])
files = ["btusb.c", "btintel.h", "btbcm.h", "btrtl.h", "btmtk.h"]

for fname in files:
    for tag in (f"v{kver}", "master"):
        url = f"https://raw.githubusercontent.com/torvalds/linux/{tag}/drivers/bluetooth/{fname}"
        try:
            urllib.request.urlretrieve(url, fname)
            break
        except urllib.error.HTTPError:
            if tag == "master":
                raise

s = pathlib.Path("btusb.c").read_text()
nl = chr(92) + "n"

# 1. Force broken enhanced sync conn quirk on Intel 8265 (8087:0a2b)
t1 = "err = hci_register_dev(hdev);"
p1 = (
    "if (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b) {\n"
    f"\t\tdev_info(&intf->dev, \"btusb-intel-8265: enabling HCI_QUIRK_BROKEN_ENHANCED_SETUP_SYNC_CONN{nl}\");\n"
    "\t\thci_set_quirk(hdev, HCI_QUIRK_BROKEN_ENHANCED_SETUP_SYNC_CONN);\n"
    "\t}\n"
    "\t" + t1
)
assert t1 in s
s = s.replace(t1, p1, 1)

# 2. Promote pending SCO_LINK to ESCO_LINK on Synchronous Connection Complete (0x2c)
#    and replenish eSCO TX credits (controller omits Number of Completed Packets for eSCO)
t2 = "return data->recv_event(hdev, skb);"
p2 = (
    "if (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b &&\n"
    "\t    skb->len >= 19 && skb->data[0] == 0x2c && skb->data[2] == 0x00 &&\n"
    "\t    skb->data[11] == ESCO_LINK) {\n"
    "\t\tbdaddr_t *ba = (bdaddr_t *)&skb->data[5];\n"
    "\t\tstruct hci_conn *conn;\n"
    "\t\tif (hdev->sco_mtu == 0) hdev->sco_mtu = 48;\n"
    "\t\tif (hdev->sco_pkts == 0) hdev->sco_pkts = 8;\n"
    "\t\thdev->sco_cnt = hdev->sco_pkts;\n"
    "\t\trcu_read_lock();\n"
    "\t\tconn = hci_conn_hash_lookup_ba(hdev, ESCO_LINK, ba);\n"
    "\t\tif (!conn) {\n"
    "\t\t\tconn = hci_conn_hash_lookup_ba(hdev, SCO_LINK, ba);\n"
    "\t\t\tif (conn)\n"
    "\t\t\t\tconn->type = ESCO_LINK;\n"
    "\t\t}\n"
    "\t\trcu_read_unlock();\n"
    "\t}\n"
    "\t" + t2
)
assert t2 in s
s = s.replace(t2, p2, 1)

# 3. Count ESCO_LINK alongside SCO_LINK when scheduling isoc altsetting changes
t3 = (
    "\tif (hci_conn_num(hdev, SCO_LINK) != data->sco_num) {\n"
    "\t\tdata->sco_num = hci_conn_num(hdev, SCO_LINK);\n"
    "\t\tdata->air_mode = evt;\n"
    "\t\tschedule_work(&data->work);\n"
    "\t}"
)
p3 = (
    "\tint sco_links = hci_conn_num(hdev, SCO_LINK);\n"
    "\tif (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b)\n"
    "\t\tsco_links += hci_conn_num(hdev, ESCO_LINK);\n"
    "\tif (sco_links != data->sco_num) {\n"
    "\t\tdata->sco_num = sco_links;\n"
    "\t\tdata->air_mode = evt;\n"
    "\t\tschedule_work(&data->work);\n"
    "\t}"
)
assert t3 in s
s = s.replace(t3, p3, 1)

# 4. Keep SCO TX credits topped up during active eSCO audio transmission
t4 = "case HCI_SCODATA_PKT:"
p4 = (
    "case HCI_SCODATA_PKT:\n"
    "\t\tif (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b) {\n"
    "\t\t\tif (hdev->sco_mtu == 0) hdev->sco_mtu = 48;\n"
    "\t\t\tif (hdev->sco_pkts == 0) hdev->sco_pkts = 8;\n"
    "\t\t\thdev->sco_cnt = hdev->sco_pkts;\n"
    "\t\t}"
)
assert t4 in s
s = s.replace(t4, p4, 1)

# 5. Allow outgoing SCO frames when ESCO_LINK is active on 8087:0a2b
t5 = "hci_conn_num(hdev, SCO_LINK) < 1)"
p5 = (
    "((le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t\t     le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b) ?\n"
    "\t\t    (hci_conn_num(hdev, SCO_LINK) + hci_conn_num(hdev, ESCO_LINK)) < 1 :\n"
    "\t\t    hci_conn_num(hdev, SCO_LINK) < 1))"
)
assert t5 in s
s = s.replace(t5, p5, 1)

# 6. Use USB isoc Alt=2 (MxPS=17, 3x17=51 bytes) instead of Alt=4 (MxPS=33) on 8087:0a2b
t6 = "if (btusb_switch_alt_setting(hdev, new_alts) < 0)"
p6 = (
    "if (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
    "\t\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b &&\n"
    "\t\t    new_alts > 0)\n"
    "\t\t\tnew_alts = 2;\n"
    "\t\t" + t6
)
assert t6 in s
s = s.replace(t6, p6, 1)

pathlib.Path("btusb.c").write_text(s)

