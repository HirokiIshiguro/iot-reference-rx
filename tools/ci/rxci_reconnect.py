"""Evidence for one boot of the reconnect test image (software TLS 1.2)."""
import re


class ReconnectTrace:
    def __init__(self, cellular=False):
        self.index = 0
        self.nonce = None
        self.error = None
        if cellular:
            # The module has the IP stack: no events of the network and of DHCP.
            self.expected = ["START"]
            for cycle in range(5):
                if cycle:
                    self.expected += [f"HOLD {cycle}", f"DISCONNECTED {cycle}", f"RESTORE {cycle}"]
                self.expected += ["TLSv1.2", f"MQTT {cycle + 1}", *(["SUB"] if cycle == 0 else []),
                                  *(f"{kind} {cycle}" for kind in ("PUB", "ACK", "RX"))]
            self.expected.append("PASS")
            return
        # No DHCP reply after the start: the default IP address, and later a lease.
        self.expected = ["START", "UP 1", "DOWN 1"]
        for cycle in range(5):
            if cycle:
                self.expected += [f"HOLD {cycle}", f"DOWN {cycle + 1}", f"DISCONNECTED {cycle}",
                                  f"RESTORE {cycle}"]
            self.expected += ["DHCP", f"UP {cycle + 2}", "TLSv1.2", f"MQTT {cycle + 1}"]
            if cycle == 0:
                self.expected.append("SUB")
            self.expected += [f"{kind} {cycle}" for kind in ("PUB", "ACK", "RX")]
        # No DHCP reply to the renewals: the lease is used until it ends.
        self.expected += ["STOP", "PUB 5", "ACK 5", "RX 5", "DOWN 6", "DISCONNECTED 5",
                          "DHCP", "UP 7", "TLSv1.2", "MQTT 6", "PUB 6", "ACK 6", "RX 6", "PASS"]

    @property
    def passed(self):
        return self.error is None and self.index == len(self.expected)

    @property
    def waiting_for(self):
        return "end" if self.index == len(self.expected) else self.expected[self.index]

    def feed(self, line):
        if self.error or self.passed:
            return
        if self.index and any(text in line.lower() for text in ("jump to user program", "software reset", "bootloader")):
            self.error = "Unexpected reset during reconnect test"
            return
        tls = re.search(r"TLS handshake successful: version\s+(\S+)", line)
        marker = re.search(r"(?:^|\s)RX263 (.+)$", line)
        if not tls and not marker:
            return
        actual = tls[1] if tls else marker[1]
        payload = re.fullmatch(r"(PUB|ACK|RX) RX263-([0-9a-fA-F]{8})-([0-6])", actual)
        if payload:
            if self.nonce is None and actual.startswith("PUB "):
                self.nonce = payload[2]
            if payload[2] != self.nonce:
                self.error = "Mismatched reconnect payload"
                return
            actual = f"{payload[1]} {payload[3]}"
        if actual == "TLSv1.2" and self.waiting_for == "MQTT 1":
            # The IP address changed while the agent was looking up the server, so it connects again.
            return
        if actual != self.waiting_for:
            self.error = f"Expected {self.waiting_for}, got {actual}"
        else:
            self.index += 1
