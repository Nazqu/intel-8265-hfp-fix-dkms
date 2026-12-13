#!/usr/bin/env python3
import os
import pathlib
import shutil
import sys
import urllib.error
import urllib.request

FILES = ["btusb.c", "btintel.h", "btbcm.h", "btrtl.h", "btmtk.h"]


def patch_btusb(src_text: str) -> str:
    nl = chr(92) + "n"
    s = src_text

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
    assert t1 in s, "Anchor t1 missing"
    s = s.replace(t1, p1, 1)

    # 2. Promote pending SCO_LINK to ESCO_LINK on Synchronous Connection Complete (0x2c)
    #    and replenish eSCO TX credits (controller omits Number of Completed Packets for eSCO)
    t2 = next((l for l in s.splitlines() if "data->recv_event(" in l), None)
    assert t2 is not None, "Anchor t2 missing"
    p2 = (
        "\tif (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b &&\n"
        "\t    skb->len >= 19 && skb->data[0] == 0x2c && skb->data[2] == 0x00 &&\n"
        "\t    skb->data[11] == ESCO_LINK) {\n"
        "\t\tstruct hci_dev *ev_hdev = data->hdev;\n"
        "\t\tbdaddr_t *ba = (bdaddr_t *)&skb->data[5];\n"
        "\t\tstruct hci_conn *conn;\n"
        "\t\tif (ev_hdev->sco_mtu == 0) ev_hdev->sco_mtu = 48;\n"
        "\t\tif (ev_hdev->sco_pkts == 0) ev_hdev->sco_pkts = 8;\n"
        "\t\tev_hdev->sco_cnt = ev_hdev->sco_pkts;\n"
        "\t\trcu_read_lock();\n"
        "\t\tconn = hci_conn_hash_lookup_ba(ev_hdev, ESCO_LINK, ba);\n"
        "\t\tif (!conn) {\n"
        "\t\t\tconn = hci_conn_hash_lookup_ba(ev_hdev, SCO_LINK, ba);\n"
        "\t\t\tif (conn)\n"
        "\t\t\t\tconn->type = ESCO_LINK;\n"
        "\t\t}\n"
        "\t\trcu_read_unlock();\n"
        "\t}\n"
        + t2
    )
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
    assert t3 in s, "Anchor t3 missing"
    s = s.replace(t3, p3, 1)

    # 4. Keep SCO TX credits topped up during active eSCO audio transmission
    t4 = "case HCI_SCODATA_PKT:"
    p4 = (
        "case HCI_SCODATA_PKT:\n"
        "\t\tif (le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t\t    le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idProduct) == 0x0a2b) {\n"
        "\t\t\tif (hdev->sco_mtu == 0) hdev->sco_mtu = 48;\n"
        "\t\t\tif (hdev->sco_pkts == 0) hdev->sco_pkts = 8;\n"
        "\t\t\thdev->sco_cnt = hdev->sco_pkts;\n"
        "\t\t}"
    )
    assert t4 in s, "Anchor t4 missing"
    s = s.replace(t4, p4, 1)

    # 5. Allow outgoing SCO frames when ESCO_LINK is active on 8087:0a2b
    t5 = "hci_conn_num(hdev, SCO_LINK) < 1)"
    p5 = (
        "((le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t\t     le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idProduct) == 0x0a2b) ?\n"
        "\t\t    (hci_conn_num(hdev, SCO_LINK) + hci_conn_num(hdev, ESCO_LINK)) < 1 :\n"
        "\t\t    hci_conn_num(hdev, SCO_LINK) < 1))"
    )
    assert t5 in s, "Anchor t5 missing"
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
    assert t6 in s, "Anchor t6 missing"
    s = s.replace(t6, p6, 1)

    return s


def acquire_sources(krel: str, kver: str) -> None:
    script_dir = pathlib.Path(__file__).resolve().parent
    candidates = [
        pathlib.Path(f"/lib/modules/{krel}/source/drivers/bluetooth"),
        pathlib.Path(f"/usr/src/linux-{krel}/drivers/bluetooth"),
        script_dir / "upstream" / f"v{kver}",
    ]
    upstream_root = script_dir / "upstream"
    if upstream_root.is_dir():
        versions = sorted(
            (p for p in upstream_root.iterdir() if p.is_dir() and p.name.startswith("v")),
            key=lambda p: [int(x) for x in p.name[1:].split(".") if x.isdigit()],
            reverse=True,
        )
        candidates.extend(versions)

    for src_dir in candidates:
        if all((src_dir / f).is_file() for f in FILES):
            for f in FILES:
                shutil.copy2(src_dir / f, pathlib.Path(f))
            return

    base = "https" + chr(58) + "//raw.githubusercontent." + "com/torvalds/linux"
    for f in FILES:
        for tag in (f"v{kver}", "master"):
            url = f"{base}/{tag}/drivers/bluetooth/{f}"
            try:
                urllib.request.urlretrieve(url, f)
                break
            except urllib.error.HTTPError:
                if tag == "master":
                    raise


if __name__ == "__main__":
    if "--verify" in sys.argv:
        for p in sorted(pathlib.Path("upstream").glob("v*/btusb.c")):
            patch_btusb(p.read_text())
            print("Verified patch anchors on", p)
        sys.exit(0)

    krel = os.environ.get("kernelver") or (sys.argv[1] if len(sys.argv) > 1 else os.uname().release)
    kver = ".".join(krel.split("-")[0].split(".")[:2])
    acquire_sources(krel, kver)
    btusb = pathlib.Path("btusb.c")
    btusb.write_text(patch_btusb(btusb.read_text()))

