"""Verilog identifier rules and names for the wrapper's shared scope."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import count

from .models import PortDirection, parse_endpoint_ref


CLOCK_PATTERNS = (r"(^|_)(clk|clock|aclk|hclk|pclk|sclk|mclk)(_|$)",)
RESET_PATTERNS = (r"(^|_)([ahps]?rst|[ahp]?reset)(?:_?n)?(?:_(?:in|out|i|o))?$",)
_CLOCK = re.compile(r"(?:(.*)_)?(clk|clock|aclk|hclk|pclk|sclk|mclk)(?:_(.+))?")
_RESET = re.compile(r"(?:(.*?)_)?([ahps]?rst|[ahp]?reset)(_?n[io]?)?")
_DIRECTION_SUFFIX = re.compile(r"_(?:i|o|in|out)$")
_NON_CLOCK_SUFFIXES = frozenset("en enable sel gate req ack valid ready div cnt count err status".split())
_TIMING_DOMAINS = {"aclk": "axi", "hclk": "ahb", "pclk": "apb", "mclk": "memory", "sclk": "serial",
                   "areset": "axi", "hreset": "ahb", "preset": "apb", "hrst": "ahb", "prst": "apb"}


@dataclass(frozen=True)
class TimingSignal:
    kind: str
    domain: str
    polarity: str = ""
    synchronization: str = ""


def classify_timing(name: str) -> TimingSignal | None:
    label = _DIRECTION_SUFFIX.sub("", name.lower())
    if match := _RESET.fullmatch(label):
        prefix, reset, low = match.groups()
        domain = prefix or _TIMING_DOMAINS.get(reset, "default")
        synchronization = {"arst": "asynchronous", "srst": "synchronous"}.get(reset, "")
        return TimingSignal("reset", domain, "active_low" if low else "active_high", synchronization)
    if match := _CLOCK.fullmatch(label):
        prefix, clock, suffix = match.groups()
        if suffix in _NON_CLOCK_SUFFIXES:
            return None
        return TimingSignal("clock", prefix or suffix or _TIMING_DOMAINS.get(clock, "default"))
    return None


def endpoint_drives(ref, port):
    return port.direction == (PortDirection.INPUT if ref.startswith("TOP:") else PortDirection.OUTPUT)


def endpoint_receives(ref, port):
    return port.direction == (PortDirection.OUTPUT if ref.startswith("TOP:") else PortDirection.INPUT)


_AXI_FORWARD = {
    *(f"{channel}{suffix}" for channel in ("aw", "ar") for suffix in
      "id addr len size burst lock cache prot qos region user valid".split()),
    "wid", "wdata", "wstrb", "wlast", "wuser", "wvalid", "bready", "rready",
}
_AXI_REVERSE = {
    "awready", "arready", "wready", "bid", "bresp", "buser", "bvalid",
    "rid", "rdata", "rresp", "rlast", "ruser", "rvalid",
}
_AXI4_EVIDENCE = set("awid arid awlen arlen awburst arburst wlast rlast bid rid".split())
_AXI_REQUIRED = set("awaddr awvalid awready wdata wstrb wvalid wready bresp bvalid bready "
                    "araddr arvalid arready rdata rresp rvalid rready".split())
_INTERFACE_SIGNALS = {
    "apb": (
        set("paddr pwrite pwdata psel penable pstrb pprot pnse pwakeup pauser pwuser".split()),
        set("prdata pready pslverr pruser pbuser".split()),
        set("paddr pwrite psel penable pwdata prdata pready".split()),
    ),
    "ahb": (
        set("haddr htrans hwrite hsize hburst hprot hmastlock hsel hwdata hreadyin hmaster hnonsec hexcl".split()),
        set("hrdata hready hreadyout hresp hexokay".split()),
        set("haddr htrans hwrite hready hresp hwdata hrdata".split()),
    ),
    "wishbone": (
        set("cyc stb we adr sel cti bte lock".split()),
        set("ack stall err rty".split()),
        set("cyc stb ack we adr".split()),
    ),
    "axi": (_AXI_FORWARD, _AXI_REVERSE, _AXI_REQUIRED),
    "sram": (set("req we addr wdata be cs en".split()), {"rdata", "ready", "ack"}, {"addr"}),
    "fifo": ({"wr_en", "rd_en", "din"}, {"dout", "empty", "full", "almost_empty", "almost_full"}, {"din", "dout"}),
    "valid-ready": ({"valid", "data", "payload", "last", "keep", "strb", "user", "id", "dest"}, {"ready"},
                    {"valid", "ready"}),
}
_ALIASES = {"fifo": {"wren": "wr_en", "rden": "rd_en"}, "wishbone": {"dat": "dat", "data": "dat"}}
_SIGNAL_STEMS = {
    protocol: forward | reverse | aliases.keys()
    for protocol, (forward, reverse, _) in _INTERFACE_SIGNALS.items()
    for aliases in (_ALIASES.get(protocol, {}),)
}


@dataclass(frozen=True)
class InterfaceMember:
    interfaceId: str
    owner: str
    protocol: str
    role: str
    prefix: str
    stem: str
    endpoint: str


@dataclass(frozen=True)
class InterfaceGroup:
    interface_id: str
    owner: str
    protocol: str
    role: str
    prefix: str
    members: tuple[InterfaceMember, ...]
    missing: tuple[str, ...]
    duplicates: tuple[str, ...]


def signal_name(name):
    """Normalize case and pin direction suffixes for explicit bundle matching."""
    return _DIRECTION_SUFFIX.sub("", name.lower())


def _member_stem(label, offsets, protocol):
    for offset in offsets:
        stem = label[offset:]
        if protocol == "axi":
            stem = stem.replace("_", "")
        if stem in _SIGNAL_STEMS[protocol]:
            return offset, _ALIASES.get(protocol, {}).get(stem, stem)
    return None


def explicit_signal_stem(name):
    """Find a canonical stem for signal pairs the user bundled explicitly."""
    label = signal_name(name)
    offsets = (0, *(match.end() for match in re.finditer("_", label)))
    for offset in offsets:
        for protocol in _SIGNAL_STEMS:
            if split := _member_stem(label, (offset,), protocol):
                return split[1]
    return label


def _interface_protocol(protocol, prefix, stems, members, ports):
    if len(stems) < 2:
        return None
    if protocol == "axi":
        if stems <= {"wdata", "rdata"}:
            return None
        if stems & _AXI4_EVIDENCE:
            return "axi4"
        if re.search(r"(?:^|_)axi_?lite(?:_|$)|(?:^|_)axi4_?lite(?:_|$)", prefix) or _AXI_REQUIRED <= stems:
            return "axi-lite"
        return "axi"
    if protocol == "sram" and not ("req" in stems or "addr" in stems and stems & {"we", "wdata", "rdata", "cs"}):
        return None
    if protocol == "fifo" and not stems & {"wr_en", "rd_en", "empty", "full"}:
        return None
    if protocol == "wishbone" and not stems & {"cyc", "stb", "ack"}:
        return None
    if protocol == "valid-ready":
        valid = [ref for ref, stem in members if stem == "valid"]
        ready = [ref for ref, stem in members if stem == "ready"]
        if not any(
            endpoint_drives(a, ports[a]) and endpoint_receives(b, ports[b])
            or endpoint_receives(a, ports[a]) and endpoint_drives(b, ports[b])
            for a in valid for b in ready
        ):
            return None
    return protocol


def recognize_interfaces(ports) -> list[InterfaceGroup]:
    """Group signals by protocol vocabulary, owner, prefix and observed role."""
    candidates = defaultdict(list)
    for ref, port in ports.items():
        _, owner, name = parse_endpoint_ref(ref)
        label = signal_name(name)
        offsets = (0, *(match.end() for match in re.finditer("_", label)))
        for protocol in _SIGNAL_STEMS:
            if split := _member_stem(label, offsets, protocol):
                offset, stem = split
                candidates[owner, protocol, label[:offset]].append((ref, stem))

    groups = []
    claimed = set()
    # Strong protocol signatures claim their overlapping generic data signals first.
    for (owner, protocol, prefix), signals in sorted(
        candidates.items(), key=lambda item: (list(_INTERFACE_SIGNALS).index(item[0][1]), item[0])
    ):
        signals = [(ref, stem) for ref, stem in signals if ref not in claimed]
        counts = Counter(stem for _, stem in signals)
        detected = _interface_protocol(protocol, prefix, counts.keys(), signals, ports)
        if detected is None:
            continue
        forward, reverse, required = _INTERFACE_SIGNALS[protocol]
        votes = {
            endpoint_drives(ref, ports[ref]) == (stem in forward)
            for ref, stem in signals if stem in forward or stem in reverse
            if ports[ref].direction != PortDirection.INOUT
        }
        role = "master" if votes == {True} else "slave" if votes == {False} else "unknown"
        if protocol == "wishbone" and role != "unknown":
            signals = [
                (ref, ("wdata" if endpoint_drives(ref, ports[ref]) == (role == "master") else "rdata")
                 if stem == "dat" else stem)
                for ref, stem in signals
            ]
            counts = Counter(stem for _, stem in signals)
        interface_id = f"{owner}::bus:{detected}" + (f":{prefix.rstrip('_')}" if prefix else "")
        groups.append(InterfaceGroup(
            interface_id, owner, detected, role, prefix,
            tuple(InterfaceMember(interface_id, owner, detected, role, prefix, stem, ref)
                  for ref, stem in sorted(signals)),
            tuple(sorted(required - counts.keys())),
            tuple(sorted(stem for stem, count in counts.items() if count > 1)),
        ))
        claimed.update(ref for ref, _ in signals)
    return sorted(groups, key=lambda group: group.interface_id)

VERILOG_KEYWORDS = frozenset("""
accept_on alias always always_comb always_ff always_latch and assert assign assume automatic
before begin bind bins binsof bit break buf bufif0 bufif1 byte case casex casez cell chandle
checker class clocking cmos config const constraint context continue cover covergroup coverpoint
cross deassign default defparam design disable dist do edge else end endcase endchecker endclass
endclocking endconfig endfunction endgenerate endgroup endinterface endmodule endpackage endprimitive
endprogram endproperty endsequence endspecify endtable endtask enum event eventually expect export
extends extern final first_match for force foreach forever fork forkjoin function generate genvar
global highz0 highz1 if iff ifnone ignore_bins illegal_bins implements implies import incdir include
initial inout input inside instance int integer interconnect intersect interface join join_any join_none
large let liblist library local localparam logic longint macromodule matches medium modport module nand
negedge nettype new nexttime nmos nor noshowcancelled not notif0 notif1 null or output package packed
parameter pmos posedge primitive priority program property protected pull0 pull1 pulldown pullup
pulsestyle_ondetect pulsestyle_onevent pure rand randc randcase randsequence rcmos real realtime ref
reg reject_on release repeat restrict return rnmos rpmos rtran rtranif0 rtranif1 s_always s_eventually
s_nexttime s_until s_until_with scalared sequence shortint shortreal showcancelled signed small soft
solve specify specparam static string strong strong0 strong1 struct super supply0 supply1 sync_accept_on
sync_reject_on table tagged task this throughout time timeprecision timeunit tran tranif0 tranif1 tri
tri0 tri1 triand trior trireg type typedef union unique unique0 unsigned until until_with untyped use
uwire var vectored virtual void wait wait_order wand weak weak0 weak1 while wildcard wire with within
wor xnor xor
""".split())


def is_valid_identifier(name: str) -> bool:
    return (
        bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))
        and name not in VERILOG_KEYWORDS
        and name.upper() != "TOP"
    )


def sanitize_identifier(raw: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", raw)
    name = re.sub(r"_+", "_", name).strip("_") or "sig"
    return name if is_valid_identifier(name) else f"n_{name}"


def is_scope_name_available(project, name, *, allow_top_port=None, ignore_net_id=None, ignore_instance=None):
    return (
        is_valid_identifier(name)
        and (name not in project.instances or name == ignore_instance)
        and (name not in project.top_ports or name == allow_top_port)
        and all(net.net_name != name or net.net_id == ignore_net_id for net in project.nets.values())
    )


def _suggest(project, candidates, suffix_start, *, allow_top_port=None):
    candidates = list(dict.fromkeys(candidates))
    for name in candidates:
        if is_scope_name_available(project, name, allow_top_port=allow_top_port):
            return name
    for number in count(suffix_start):
        name = f"{candidates[0]}_{number}"
        if is_scope_name_available(project, name):
            return name


def suggest_instance_name(project, module_name):
    return _suggest(project, [sanitize_identifier(f"u_{module_name}")], 2)


def suggest_top_port_name(project, instance_name, port_name):
    plain_name = sanitize_identifier(port_name)
    if plain_name.lower() == "n_top" and re.sub(r"[^A-Za-z0-9]+", "", port_name).upper() == "TOP":
        plain_name = "top_port"
    qualified = sanitize_identifier(f"{instance_name}_{port_name}")
    return _suggest(project, [plain_name, qualified], 2)


def _suggest_endpoint_net(project, src_ref, dst_ref, *, inout):
    src_top, src_owner, src_port = parse_endpoint_ref(src_ref)
    dst_top, dst_owner, dst_port = parse_endpoint_ref(dst_ref)
    top_port = src_port if src_top else dst_port if dst_top else None
    candidates = [src_port, f"{src_owner}_{src_port}"]
    if inout:
        candidates.append(f"{dst_owner}_{dst_port}")
    names = [sanitize_identifier(name) for name in candidates]
    if top_port:
        names.insert(0, top_port)
    return _suggest(project, names, 1, allow_top_port=top_port)


def suggest_net_name(project, src_ref, dst_ref):
    return _suggest_endpoint_net(project, src_ref, dst_ref, inout=False)


def suggest_inout_net_name(project, src_ref, dst_ref):
    return _suggest_endpoint_net(project, src_ref, dst_ref, inout=True)
