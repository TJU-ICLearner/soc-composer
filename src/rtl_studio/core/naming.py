"""Verilog identifier rules and names for the wrapper's shared scope."""

import re
from itertools import count

from .models import parse_endpoint_ref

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
