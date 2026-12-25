"""Regenerate the acceptance project from the bundled RTL and graph topology."""

from pathlib import Path

from rtl_studio.checker.drc import DrcChecker
from rtl_studio.core.models import ProjectSettings, make_inst_ref, make_top_ref
from rtl_studio.core.project import Project
from rtl_studio.parser.slang_parser import parse_files


def build_project(example_dir: Path) -> Project:
    rtl = example_dir / "rtl"
    modules = ("clk_gen", "rst_ctrl", "apb_slave", "sram_ctrl", "fifo", "gpio_ctrl")
    files = [str(rtl / f"{module}.sv") for module in modules]
    project = Project("Acceptance Example", settings=ProjectSettings(
        rtl_files=files, file_order=files, top_module_name="acceptance_top",
    ))
    parsed = parse_files(files)
    project.modules = parsed.modules
    project.source_fingerprints = parsed.file_fingerprints
    for module, instance in (
        ("clk_gen", "u_clk_gen"), ("rst_ctrl", "u_rst_ctrl"), ("apb_slave", "u_apb"),
        ("sram_ctrl", "u_sram_ctrl"), ("fifo", "u_fifo"),
        ("fifo", "u_fifo64"), ("gpio_ctrl", "u_gpio"),
    ):
        overrides = {"DATA_WIDTH": "64", "ADDR_WIDTH": "6"} if instance == "u_fifo64" else None
        project.add_instance(module, instance, overrides)

    engine = project.connection_engine
    for name, width, targets in (
        ("clk_in", 1, ("u_clk_gen.clk_in",)),
        ("arst_n", 1, ("u_rst_ctrl.arst_n", "u_clk_gen.rst_n")),
        ("paddr", 8, ("u_apb.paddr",)),
        ("pwrite", 1, ("u_apb.pwrite",)),
        ("pwdata", 32, ("u_apb.pwdata",)),
        ("sram_req", 1, ("u_sram_ctrl.req",)),
        ("sram_we", 1, ("u_sram_ctrl.we",)),
        ("sram_addr", 8, ("u_sram_ctrl.addr",)),
        ("sram_wdata", 32, ("u_sram_ctrl.wdata",)),
        ("fifo64_wr_en", 1, ("u_fifo64.wr_en",)),
        ("fifo64_rd_en", 1, ("u_fifo64.rd_en",)),
        ("fifo64_din", 64, ("u_fifo64.din",)),
        ("gpio_oe", 8, ("u_gpio.oe",)),
        ("gpio_out", 8, ("u_gpio.out_data",)),
    ):
        project.add_top_port(name, "input", width=width)
        for target in targets:
            engine.connect(make_top_ref(name), target)

    for source, targets in (
        ("u_clk_gen.clk_out", (
            "u_rst_ctrl.clk", "u_apb.pclk", "u_sram_ctrl.clk", "u_fifo.clk", "u_fifo64.clk", "u_gpio.clk",
        )),
        ("u_rst_ctrl.srst_n", (
            "u_apb.presetn", "u_sram_ctrl.rst_n", "u_fifo.rst_n", "u_fifo64.rst_n", "u_gpio.rst_n",
        )),
    ):
        for target in targets:
            engine.connect(source, target)

    for name, source in (
        ("prdata", "u_apb.prdata"), ("pslverr", "u_apb.pslverr"),
        ("sram_rdata", "u_sram_ctrl.rdata"), ("sram_ready", "u_sram_ctrl.ready"),
        ("fifo64_dout", "u_fifo64.dout"), ("fifo64_empty", "u_fifo64.empty"),
        ("fifo64_full", "u_fifo64.full"), ("gpio_in", "u_gpio.in_data"),
    ):
        port = project.get_endpoint(source)
        project.add_top_port(name, "output", width=port.width)
        engine.connect(source, make_top_ref(name))

    project.add_top_port("gpio", "inout", width=8)
    engine.connect(make_top_ref("gpio"), "u_gpio.gpio")
    for name, expression in (("wr_en", "1'b0"), ("rd_en", "1'b0"), ("din", "32'b0")):
        engine.set_tie_off(make_inst_ref("u_fifo", name), expression)
    return project


def main():
    directory = Path(__file__).resolve().parent
    project = build_project(directory)
    report = DrcChecker.run(project)
    if report.error_count or report.warning_count != 3:
        raise RuntimeError(report.format_table())

    # Graph identifiers are opaque. Normalize them to stable IDs for the
    # checked-in example so regeneration produces a reviewable diff.
    net_ids = {net_id: f"net_{index}" for index, net_id in enumerate(project.nets, 1)}
    for net in project.nets.values():
        net.net_id = net_ids[net.net_id]
    project.nets = {net.net_id: net for net in project.nets.values()}
    for index, conn in enumerate(project.connections.values(), 1):
        conn.conn_id = f"conn_{index}"
        conn.net_id = net_ids[conn.net_id]
    project.connections = {conn.conn_id: conn for conn in project.connections.values()}
    return project.save(directory / "acceptance_example.rtlis")


if __name__ == "__main__":
    print(main())
