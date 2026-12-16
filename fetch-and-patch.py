#!/usr/bin/env python3
import os
import pathlib
import shutil
import sys
import urllib.error
import urllib.request

FILES = ["btusb.c", "btintel.h", "btbcm.h", "btrtl.h", "btmtk.h"]


def quirk_lines(krel: str) -> tuple[str, str]:
    inc = pathlib.Path(f"/lib/modules/{krel}/build/include/net/bluetooth")
    hci_h = (inc / "hci.h").read_text() if (inc / "hci.h").is_file() else ""
    pre_lines = []
    if "HCI_QUIRK_WIDEBAND_SPEECH_SUPPORTED" in hci_h:
        pre_lines.append('\t\t' + "hci_set_quirk(hdev, HCI_QUIRK_WIDEBAND_SPEECH_SUPPORTED);")
    if "HCI_QUIRK_BROKEN_ENHANCED_SETUP_SYNC_CONN" in hci_h:
        pre_lines.append('\t\t' + "hci_set_quirk(hdev, HCI_QUIRK_BROKEN_ENHANCED_SETUP_SYNC_CONN);")
    return '\n'.join(pre_lines), ""

def patch_btusb(src_text: str, krel: str) -> str:
    nl = chr(92) + "n"
    s = src_text
    pre_q, post_q = quirk_lines(krel)

    # 0. In-flight TX eSCO URB counter (declared before btusb_recv_event / btusb_isoc_tx_complete)
    t_inflight = "struct btusb_data {"
    p_inflight = "static atomic_t btusb_8265_tx_inflight = ATOMIC_INIT(0);\n\n" + t_inflight
    assert t_inflight in s, "Anchor t_inflight missing"
    s = s.replace(t_inflight, p_inflight, 1)

    # 1a. Wrap hdev->setup so Wideband Speech stays set after btintel_setup_combined()
    t0 = "static int btusb_probe("
    p0 = (
        "static int (*orig_intel_setup)(struct hci_dev *hdev);\n\n"
        "static int btusb_intel_8265_setup(struct hci_dev *hdev)\n"
        "{\n"
        "\tint err = orig_intel_setup(hdev);\n\n"
        + (pre_q + "\n" if pre_q else "")
        + "\treturn err;\n"
        "}\n\n"
        + t0
    )
    assert t0 in s, "Anchor t0 missing"
    s = s.replace(t0, p0, 1)

    t1 = "err = hci_register_dev(hdev);"
    p1_pre = (
        "if (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b) {\n"
        f"\t\tdev_info(&intf->dev, \"btusb-intel-8265: enabling 16 kHz mSBC Wideband Speech support{nl}\");\n"
        + (pre_q + "\n" if pre_q else "")
        + "\t\tif (hdev->setup && hdev->setup != btusb_intel_8265_setup) {\n"
        "\t\t\torig_intel_setup = hdev->setup;\n"
        "\t\t\thdev->setup = btusb_intel_8265_setup;\n"
        "\t\t}\n"
        "\t\thdev->sco_mtu = 60;\n"
        "\t}\n"
        "\t" + t1
    )
    assert t1 in s, "Anchor t1 missing"
    s = s.replace(t1, p1_pre, 1)

    # 1b. Enforce 60-byte SCO MTU and clear broken-WBS quirks right after hci_register_dev()
    lines = s.splitlines()
    reg_idx = next((i for i, l in enumerate(lines) if "err = hci_register_dev(hdev);" in l), None)
    assert reg_idx is not None, "Anchor t1b missing"
    insert_idx = reg_idx + 3
    p1_post = [
        "\tif (le16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&",
        "\t    le16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b) {",
        post_q,
        "\t\thdev->sco_mtu = 60;",
        "\t}",
    ]
    lines[insert_idx:insert_idx] = [x for x in p1_post if x]
    s = "\n".join(lines) + "\n"

    # 2. Promote pending SCO_LINK to ESCO_LINK on Synchronous Connection Complete (0x2c),
    #    sync sco_mtu to negotiated tx_pkt_len, and replenish eSCO TX credits
    #    (controller omits Number of Completed Packets for eSCO)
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
        "\t\t__u16 tx_len = (__u16)(skb->data[16] | (skb->data[17] << 8));\n"
        "\t\tif (tx_len > 0 && tx_len <= 64)\n"
        "\t\t\tev_hdev->sco_mtu = tx_len;\n"
        "\t\telse if (ev_hdev->sco_mtu == 0)\n"
        "\t\t\tev_hdev->sco_mtu = 60;\n"
        "\t\tif (ev_hdev->sco_pkts == 0) ev_hdev->sco_pkts = 8;\n"
        "\t\tev_hdev->sco_cnt = ev_hdev->sco_pkts;\n"
        "\t\tatomic_set(&btusb_8265_tx_inflight, 0);\n"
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

    # 3. Silently discard Intel 8265 zero-handle idle/padding ISOC frames (00 00 18 / 00 00 00)
    #    sent before the first air eSCO packet arrives instead of failing with -EILSEQ
    t3 = (
        "\t\t\tif (skb_tailroom(skb) < hci_skb_expect(skb) ||\n"
        "\t\t\t    !btusb_validate_sco_handle(data->hdev, hdr)) {\n"
        "\t\t\t\tkfree_skb(skb);\n"
        "\t\t\t\tskb = NULL;\n\n"
        "\t\t\t\terr = -EILSEQ;\n"
        "\t\t\t\tbreak;\n"
        "\t\t\t}"
    )
    p3 = (
        "\t\t\tif (skb_tailroom(skb) < hci_skb_expect(skb) ||\n"
        "\t\t\t    !btusb_validate_sco_handle(data->hdev, hdr)) {\n"
        "\t\t\t\tbool is_idle_8265 =\n"
        "\t\t\t\t\tle16_to_cpu(data->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t\t\t\t\tle16_to_cpu(data->udev->descriptor.idProduct) == 0x0a2b &&\n"
        "\t\t\t\t\thdr->handle == 0 &&\n"
        "\t\t\t\t\t(hdr->dlen == 0 || hdr->dlen == 24 || hdr->dlen == 48 || hdr->dlen == 60) &&\n"
        "\t\t\t\t\t!memchr_inv(buffer, 0, count);\n"
        "\t\t\t\tkfree_skb(skb);\n"
        "\t\t\t\tskb = NULL;\n\n"
        "\t\t\t\tif (!is_idle_8265)\n"
        "\t\t\t\t\terr = -EILSEQ;\n"
        "\t\t\t\tbreak;\n"
        "\t\t\t}"
    )
    assert t3 in s, "Anchor t3 missing"
    s = s.replace(t3, p3, 1)

    # 4. Track in-flight TX eSCO URBs and replenish sco_cnt on USB ISOC completion
    #    (paced by USB bus completion instead of bursting unconditionally on send)
    t4 = "case HCI_SCODATA_PKT:"
    p4 = (
        "case HCI_SCODATA_PKT:\n"
        "\t\tif (le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t\t    le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idProduct) == 0x0a2b) {\n"
        "\t\t\tif (hdev->sco_pkts == 0)\n"
        "\t\t\t\thdev->sco_pkts = 8;\n"
        "\t\t\tatomic_inc(&btusb_8265_tx_inflight);\n"
        "\t\t}"
    )
    assert s.count(t4) == 2, f"Expected 2 occurrences of t4, found {s.count(t4)}"
    s = s.replace(t4, p4)

    t4b = (
        "\tif (!urb->status)\n"
        "\t\thdev->stat.byte_tx += urb->transfer_buffer_length;\n"
        "\telse\n"
        "\t\thdev->stat.err_tx++;\n\n"
        "done:"
    )
    p4b = (
        "\tif (!urb->status)\n"
        "\t\thdev->stat.byte_tx += urb->transfer_buffer_length;\n"
        "\telse\n"
        "\t\thdev->stat.err_tx++;\n\n"
        "\tif (le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idVendor) == 0x8087 &&\n"
        "\t    le16_to_cpu(((struct btusb_data *)hci_get_drvdata(hdev))->udev->descriptor.idProduct) == 0x0a2b) {\n"
        "\t\tint inflight = atomic_dec_return(&btusb_8265_tx_inflight);\n"
        "\t\tint avail;\n"
        "\t\tif (inflight < 0) {\n"
        "\t\t\tatomic_set(&btusb_8265_tx_inflight, 0);\n"
        "\t\t\tinflight = 0;\n"
        "\t\t}\n"
        "\t\tavail = (int)hdev->sco_pkts - inflight;\n"
        "\t\tif (avail > 0)\n"
        "\t\t\tWRITE_ONCE(hdev->sco_cnt, avail);\n"
        "\t\tqueue_work(hdev->workqueue, &hdev->tx_work);\n"
        "\t}\n\n"
        "done:"
    )
    assert s.count(t4b) == 1, f"Expected 1 occurrence of t4b (isoc_tx_complete), found {s.count(t4b)}"
    s = s.replace(t4b, p4b, 1)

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
    krel = os.environ.get("kernelver") or (sys.argv[1] if len(sys.argv) > 1 else os.uname().release)
    if "--verify" in sys.argv:
        for p in sorted(pathlib.Path("upstream").glob("v*/btusb.c")):
            patch_btusb(p.read_text(), krel)
            print("Verified patch anchors on", p)
        sys.exit(0)

    kver = ".".join(krel.split("-")[0].split(".")[:2])
    acquire_sources(krel, kver)
    btusb = pathlib.Path("btusb.c")
    btusb.write_text(patch_btusb(btusb.read_text(), krel))

