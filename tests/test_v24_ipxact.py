"""Comprehensive tests for IEEE 1685 IP-XACT XML import and export (v2.4.0 Stage C8)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from rtl_studio.core.models import (
    IpPackage,
    ModuleDefinition,
    ModuleParseStatus,
    ParameterInfo,
    PortDirection,
    PortInfo,
    PortTypeStatus,
    ProjectSettings,
)
from rtl_studio.core.project import Project
from rtl_studio.generator.ipxact_export import (
    export_module_ipxact,
    export_project_ipxact,
    write_project_ipxact,
)
from rtl_studio.parser.ipxact import (
    IPXACT_2009_NS,
    IPXACT_2014_NS,
    IpxactBusInterface,
    IpxactComponent,
    IpxactVlnv,
    ipxact_to_ip_package,
    ipxact_to_module_info,
    parse_ipxact_file,
    parse_ipxact_xml,
)
from rtl_studio.server.yaml_spec import load_stitch_yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SUBSYS_YAML = REPO_ROOT / "examples" / "subsys_demo" / "peri_subsys_top.stitch.yaml"
ACCEPTANCE_RTLIS = REPO_ROOT / "examples" / "acceptance_example" / "acceptance_example.rtlis"

SAMPLE_2014_AXIL_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ipxact:component
    xmlns:ipxact="http://www.accellera.org/XMLSchema/IPXACT/1685-2014"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
    xsi:schemaLocation="http://www.accellera.org/XMLSchema/IPXACT/1685-2014 http://www.accellera.org/XMLSchema/IPXACT/1685-2014/index.xsd">
  <ipxact:vendor>acme.semi</ipxact:vendor>
  <ipxact:library>peripherals</ipxact:library>
  <ipxact:name>axil_csr</ipxact:name>
  <ipxact:version>2.1</ipxact:version>
  <ipxact:busInterfaces>
    <ipxact:busInterface>
      <ipxact:name>s_axil</ipxact:name>
      <ipxact:busType vendor="amba.com" library="AMBA4" name="AXI4Lite" version="r0p0_0"/>
      <ipxact:abstractionTypes>
        <ipxact:abstractionType>
          <ipxact:abstractionRef vendor="amba.com" library="AMBA4" name="AXI4Lite_rtl" version="r0p0_0"/>
          <ipxact:portMaps>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>AWADDR</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_awaddr</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>AWVALID</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_awvalid</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>AWREADY</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_awready</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>WDATA</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_wdata</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>WSTRB</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_wstrb</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
            <ipxact:portMap>
              <ipxact:logicalPort><ipxact:name>RDATA</ipxact:name></ipxact:logicalPort>
              <ipxact:physicalPort><ipxact:name>s_axil_rdata</ipxact:name></ipxact:physicalPort>
            </ipxact:portMap>
          </ipxact:portMaps>
        </ipxact:abstractionType>
      </ipxact:abstractionTypes>
      <ipxact:slave/>
    </ipxact:busInterface>
  </ipxact:busInterfaces>
  <ipxact:model>
    <ipxact:views>
      <ipxact:view>
        <ipxact:name>rtl</ipxact:name>
        <ipxact:componentInstantiationRef>rtl_inst</ipxact:componentInstantiationRef>
      </ipxact:view>
    </ipxact:views>
    <ipxact:instantiations>
      <ipxact:componentInstantiation>
        <ipxact:name>rtl_inst</ipxact:name>
        <ipxact:language>systemVerilog</ipxact:language>
        <ipxact:moduleName>axil_csr_top</ipxact:moduleName>
      </ipxact:componentInstantiation>
    </ipxact:instantiations>
    <ipxact:ports>
      <ipxact:port>
        <ipxact:name>aclk</ipxact:name>
        <ipxact:wire><ipxact:direction>in</ipxact:direction></ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>aresetn</ipxact:name>
        <ipxact:wire><ipxact:direction>in</ipxact:direction></ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_awaddr</ipxact:name>
        <ipxact:wire>
          <ipxact:direction>in</ipxact:direction>
          <ipxact:vectors>
            <ipxact:vector>
              <ipxact:left>id('ADDR_WIDTH_ID') - 1</ipxact:left>
              <ipxact:right>0</ipxact:right>
            </ipxact:vector>
          </ipxact:vectors>
        </ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_awvalid</ipxact:name>
        <ipxact:wire><ipxact:direction>in</ipxact:direction></ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_awready</ipxact:name>
        <ipxact:wire><ipxact:direction>out</ipxact:direction></ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_wdata</ipxact:name>
        <ipxact:wire>
          <ipxact:direction>in</ipxact:direction>
          <ipxact:vectors>
            <ipxact:vector>
              <ipxact:left>DATA_WIDTH - 1</ipxact:left>
              <ipxact:right>0</ipxact:right>
            </ipxact:vector>
          </ipxact:vectors>
        </ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_wstrb</ipxact:name>
        <ipxact:wire>
          <ipxact:direction>in</ipxact:direction>
          <ipxact:vectors>
            <ipxact:vector>
              <ipxact:left>DATA_WIDTH / 8 - 1</ipxact:left>
              <ipxact:right>0</ipxact:right>
            </ipxact:vector>
          </ipxact:vectors>
        </ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>s_axil_rdata</ipxact:name>
        <ipxact:wire>
          <ipxact:direction>out</ipxact:direction>
          <ipxact:vectors>
            <ipxact:vector>
              <ipxact:left>id('DATA_WIDTH') - 1</ipxact:left>
              <ipxact:right>0</ipxact:right>
            </ipxact:vector>
          </ipxact:vectors>
        </ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>gpio_pad</ipxact:name>
        <ipxact:wire>
          <ipxact:direction>inout</ipxact:direction>
          <ipxact:vectors>
            <ipxact:vector>
              <ipxact:left>15</ipxact:left>
              <ipxact:right>8</ipxact:right>
            </ipxact:vector>
          </ipxact:vectors>
        </ipxact:wire>
      </ipxact:port>
      <ipxact:port>
        <ipxact:name>tlm_dbg</ipxact:name>
        <ipxact:transactional>
          <ipxact:initiative>provides</ipxact:initiative>
          <ipxact:busWidth>32</ipxact:busWidth>
        </ipxact:transactional>
      </ipxact:port>
    </ipxact:ports>
  </ipxact:model>
  <ipxact:fileSets>
    <ipxact:fileSet>
      <ipxact:name>rtl_files</ipxact:name>
      <ipxact:file>
        <ipxact:name>rtl/axil_csr_pkg.svh</ipxact:name>
        <ipxact:fileType>systemVerilogSource</ipxact:fileType>
      </ipxact:file>
      <ipxact:file>
        <ipxact:name>rtl/axil_csr_top.sv</ipxact:name>
        <ipxact:fileType>systemVerilogSource</ipxact:fileType>
      </ipxact:file>
      <ipxact:file>
        <ipxact:name>docs/datasheet.pdf</ipxact:name>
        <ipxact:fileType>user</ipxact:fileType>
      </ipxact:file>
    </ipxact:fileSet>
  </ipxact:fileSets>
  <ipxact:description>Parameterized AXI4-Lite CSR block</ipxact:description>
  <ipxact:parameters>
    <ipxact:parameter parameterId="DATA_WIDTH">
      <ipxact:name>DATA_WIDTH</ipxact:name>
      <ipxact:value>32</ipxact:value>
    </ipxact:parameter>
    <ipxact:parameter parameterId="ADDR_WIDTH_ID">
      <ipxact:name>ADDR_WIDTH</ipxact:name>
      <ipxact:value>12</ipxact:value>
    </ipxact:parameter>
  </ipxact:parameters>
</ipxact:component>
"""

SAMPLE_2009_APB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<spirit:component
    xmlns:spirit="http://www.spiritconsortium.org/XMLSchema/SPIRIT/1685-2009"
    xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <spirit:vendor>legacy.corp</spirit:vendor>
  <spirit:library>apb_lib</spirit:library>
  <spirit:name>apb_timer</spirit:name>
  <spirit:version>1.0</spirit:version>
  <spirit:busInterfaces>
    <spirit:busInterface>
      <spirit:name>apb_s</spirit:name>
      <spirit:busType spirit:vendor="amba.com" spirit:library="AMBA3" spirit:name="APB" spirit:version="r1p0_0"/>
      <spirit:abstractionType spirit:vendor="amba.com" spirit:library="AMBA3" spirit:name="APB_rtl" spirit:version="r1p0_0"/>
      <spirit:slave/>
      <spirit:portMaps>
        <spirit:portMap>
          <spirit:logicalPort><spirit:name>PADDR</spirit:name></spirit:logicalPort>
          <spirit:physicalPort><spirit:name>paddr</spirit:name></spirit:physicalPort>
        </spirit:portMap>
        <spirit:portMap>
          <spirit:logicalPort><spirit:name>PSEL</spirit:name></spirit:logicalPort>
          <spirit:physicalPort><spirit:name>psel</spirit:name></spirit:physicalPort>
        </spirit:portMap>
        <spirit:portMap>
          <spirit:logicalPort><spirit:name>PWDATA</spirit:name></spirit:logicalPort>
          <spirit:physicalPort><spirit:name>pwdata</spirit:name></spirit:physicalPort>
        </spirit:portMap>
        <spirit:portMap>
          <spirit:logicalPort><spirit:name>PRDATA</spirit:name></spirit:logicalPort>
          <spirit:physicalPort><spirit:name>prdata</spirit:name></spirit:physicalPort>
        </spirit:portMap>
      </spirit:portMaps>
    </spirit:busInterface>
  </spirit:busInterfaces>
  <spirit:model>
    <spirit:views>
      <spirit:view>
        <spirit:name>rtl_view</spirit:name>
        <spirit:language>verilog</spirit:language>
        <spirit:modelName>apb_timer_v1</spirit:modelName>
      </spirit:view>
    </spirit:views>
    <spirit:ports>
      <spirit:port>
        <spirit:name>pclk</spirit:name>
        <spirit:wire><spirit:direction>in</spirit:direction></spirit:wire>
      </spirit:port>
      <spirit:port>
        <spirit:name>presetn</spirit:name>
        <spirit:wire><spirit:direction>in</spirit:direction></spirit:wire>
      </spirit:port>
      <spirit:port>
        <spirit:name>paddr</spirit:name>
        <spirit:wire>
          <spirit:direction>in</spirit:direction>
          <spirit:vector>
            <spirit:left>ADDR_W - 1</spirit:left>
            <spirit:right>0</spirit:right>
          </spirit:vector>
        </spirit:wire>
      </spirit:port>
      <spirit:port>
        <spirit:name>psel</spirit:name>
        <spirit:wire><spirit:direction>in</spirit:direction></spirit:wire>
      </spirit:port>
      <spirit:port>
        <spirit:name>pwdata</spirit:name>
        <spirit:wire>
          <spirit:direction>in</spirit:direction>
          <spirit:vector>
            <spirit:left>31</spirit:left>
            <spirit:right>0</spirit:right>
          </spirit:vector>
        </spirit:wire>
      </spirit:port>
      <spirit:port>
        <spirit:name>prdata</spirit:name>
        <spirit:wire>
          <spirit:direction>out</spirit:direction>
          <spirit:vector>
            <spirit:left>31</spirit:left>
            <spirit:right>0</spirit:right>
          </spirit:vector>
        </spirit:wire>
      </spirit:port>
    </spirit:ports>
    <spirit:modelParameters>
      <spirit:modelParameter>
        <spirit:name>ADDR_W</spirit:name>
        <spirit:value>8</spirit:value>
      </spirit:modelParameter>
    </spirit:modelParameters>
  </spirit:model>
  <spirit:fileSets>
    <spirit:fileSet>
      <spirit:name>verilog_sources</spirit:name>
      <spirit:file>
        <spirit:name>src/apb_timer.v</spirit:name>
        <spirit:fileType>verilogSource</spirit:fileType>
      </spirit:file>
    </spirit:fileSet>
  </spirit:fileSets>
  <spirit:description>Legacy APB timer component</spirit:description>
</spirit:component>
"""


def test_parse_ipxact_2014_axil_and_converters(tmp_path):
    xml_file = tmp_path / "ip" / "axil_csr.xml"
    xml_file.parent.mkdir(parents=True)
    xml_file.write_text(SAMPLE_2014_AXIL_XML, encoding="utf-8")

    comp = parse_ipxact_file(xml_file)
    assert isinstance(comp, IpxactComponent)
    assert comp.schema_version == "1685-2014"
    assert comp.vlnv == IpxactVlnv("acme.semi", "peripherals", "axil_csr", "2.1")
    assert comp.vlnv.as_id() == "acme.semi:peripherals:axil_csr:2.1"
    assert comp.description == "Parameterized AXI4-Lite CSR block"
    assert comp.model_name == "axil_csr_top"
    assert comp.parameters == {"DATA_WIDTH": "32", "ADDR_WIDTH": "12"}
    assert comp.source_path == str(xml_file.resolve())

    # RTL files are filtered to Verilog/SV and resolved relative to XML file path.
    assert comp.rtl_files == [
        str((xml_file.parent / "rtl/axil_csr_pkg.svh").resolve()),
        str((xml_file.parent / "rtl/axil_csr_top.sv").resolve()),
    ]

    ports = {p.port_name: p for p in comp.ports}
    assert ports["aclk"].direction == PortDirection.INPUT and ports["aclk"].width == 1
    assert ports["s_axil_awaddr"].direction == PortDirection.INPUT and ports["s_axil_awaddr"].width == 12
    assert ports["s_axil_awaddr"].range == "[11:0]"
    assert ports["s_axil_awready"].direction == PortDirection.OUTPUT and ports["s_axil_awready"].width == 1
    assert ports["s_axil_wdata"].width == 32 and ports["s_axil_wdata"].range == "[31:0]"
    assert ports["s_axil_wstrb"].width == 4 and ports["s_axil_wstrb"].range == "[3:0]"
    assert ports["s_axil_rdata"].direction == PortDirection.OUTPUT and ports["s_axil_rdata"].width == 32
    assert ports["gpio_pad"].direction == PortDirection.INOUT
    assert ports["gpio_pad"].width == 8 and ports["gpio_pad"].range == "[15:8]"
    assert ports["tlm_dbg"].extra["transactional"] is True
    assert ports["tlm_dbg"].type_status == PortTypeStatus.UNSUPPORTED_INTERFACE
    assert any("transactional" in msg.lower() for msg in comp.warnings)

    assert len(comp.bus_interfaces) == 1
    bus = comp.bus_interfaces[0]
    assert bus.name == "s_axil"
    assert bus.mode == "slave"
    assert bus.bus_type == IpxactVlnv("amba.com", "AMBA4", "AXI4Lite", "r0p0_0")
    assert bus.abstraction_type == IpxactVlnv("amba.com", "AMBA4", "AXI4Lite_rtl", "r0p0_0")
    assert bus.port_maps == {
        "AWADDR": "s_axil_awaddr",
        "AWVALID": "s_axil_awvalid",
        "AWREADY": "s_axil_awready",
        "WDATA": "s_axil_wdata",
        "WSTRB": "s_axil_wstrb",
        "RDATA": "s_axil_rdata",
    }

    mod = ipxact_to_module_info(comp)
    assert isinstance(mod, ModuleDefinition)
    assert mod.module_name == "axil_csr_top"
    assert mod.has_inout is True
    assert mod.has_unknown_types is True
    assert mod.parse_status == ModuleParseStatus.WARN
    assert len(mod.ports) == len(comp.ports)
    assert {p.name: p.value_int for p in mod.parameters} == {"DATA_WIDTH": 32, "ADDR_WIDTH": 12}
    assert ModuleDefinition.from_dict(mod.to_dict()) == mod

    pkg = ipxact_to_ip_package(comp)
    assert isinstance(pkg, IpPackage)
    assert pkg.ip_name == "axil_csr"
    assert pkg.source_kind == "ipxact"
    assert pkg.top_module == "axil_csr_top"
    assert pkg.candidate_tops == ["axil_csr_top"]
    assert pkg.module_names == ["axil_csr_top"]
    assert pkg.rtl_files == comp.rtl_files
    assert IpPackage.from_dict(pkg.to_dict()) == pkg


def test_parse_ipxact_2009_apb_and_converters():
    comp = parse_ipxact_xml(SAMPLE_2009_APB_XML)
    assert comp.schema_version == "1685-2009"
    assert comp.vlnv == IpxactVlnv("legacy.corp", "apb_lib", "apb_timer", "1.0")
    assert comp.model_name == "apb_timer_v1"
    assert comp.warnings == []
    assert comp.rtl_files == ["src/apb_timer.v"]
    assert comp.parameters == {"ADDR_W": "8"}

    ports = {p.port_name: p for p in comp.ports}
    assert len(ports) == 6
    assert ports["paddr"].width == 8 and ports["paddr"].range == "[7:0]"
    assert ports["pwdata"].direction == PortDirection.INPUT and ports["pwdata"].width == 32
    assert ports["prdata"].direction == PortDirection.OUTPUT and ports["prdata"].width == 32
    assert ports["pclk"].width == 1 and ports["pclk"].range == ""

    assert len(comp.bus_interfaces) == 1
    apb = comp.bus_interfaces[0]
    assert apb.name == "apb_s"
    assert apb.mode == "slave"
    assert apb.bus_type == IpxactVlnv("amba.com", "AMBA3", "APB", "r1p0_0")
    assert apb.abstraction_type == IpxactVlnv("amba.com", "AMBA3", "APB_rtl", "r1p0_0")
    assert apb.port_maps == {
        "PADDR": "paddr",
        "PSEL": "psel",
        "PWDATA": "pwdata",
        "PRDATA": "prdata",
    }

    mod = ipxact_to_module_info(comp)
    assert mod.module_name == "apb_timer_v1"
    assert mod.parse_status == ModuleParseStatus.OK
    assert mod.has_inout is False
    assert mod.has_unknown_types is False
    assert all(p.type_ok for p in mod.ports)

    pkg = ipxact_to_ip_package(comp)
    assert pkg.ip_name == "apb_timer"
    assert pkg.top_module == "apb_timer_v1"
    assert pkg.source_kind == "ipxact"
    assert pkg.rtl_files == ["src/apb_timer.v"]


@pytest.mark.parametrize("schema_version", ["1685-2014", "1685-2009"])
def test_export_and_roundtrip_subsys_demo(schema_version, tmp_path):
    project = load_stitch_yaml(SUBSYS_YAML).project
    out_file = tmp_path / f"peri_subsys_top_{schema_version}.xml"

    written = write_project_ipxact(
        project,
        out_file,
        vendor="soc.composer",
        library="subsys",
        version="2.4",
        schema_version=schema_version,
    )
    assert written == out_file
    xml_text = out_file.read_text(encoding="utf-8")

    # Export must be deterministic.
    assert xml_text == export_project_ipxact(
        project,
        vendor="soc.composer",
        library="subsys",
        version="2.4",
        schema_version=schema_version,
    )

    root = ET.fromstring(xml_text)
    expected_ns = IPXACT_2014_NS if schema_version == "1685-2014" else IPXACT_2009_NS
    assert root.tag == f"{{{expected_ns}}}component"
    assert ("xmlns:ipxact=" if schema_version == "1685-2014" else "xmlns:spirit=") in xml_text
    assert "xmlns:xsi=" in xml_text
    assert "systemVerilogSource" in xml_text
    assert "peri_subsys_top.sv" in xml_text

    # Full round-trip verification.
    parsed = parse_ipxact_xml(xml_text)
    assert parsed.schema_version == schema_version
    assert parsed.vlnv == IpxactVlnv("soc.composer", "subsys", "peri_subsys_top", "2.4")
    assert parsed.model_name == "peri_subsys_top"
    assert parsed.rtl_files == ["peri_subsys_top.sv"]
    assert parsed.warnings == []

    assert len(parsed.ports) == len(project.top_ports)
    for port in parsed.ports:
        expected = project.top_ports[port.port_name]
        assert port.direction == expected.direction
        assert port.width == expected.width

    apb_ifaces = [bi for bi in parsed.bus_interfaces if bi.bus_type.name == "APB4"]
    assert len(apb_ifaces) == 1
    apb = apb_ifaces[0]
    assert apb.mode == "slave"
    assert apb.bus_type == IpxactVlnv("amba.com", "AMBA4", "APB4", "r0p0_0")
    assert apb.port_maps["PADDR"] == "paddr"
    assert apb.port_maps["PWDATA"] == "pwdata"
    assert apb.port_maps["PRDATA"] == "prdata"
    assert apb.port_maps["PREADY"] == "pready"
    assert apb.port_maps["PSLVERR"] == "pslverr"


@pytest.mark.parametrize("schema_version", ["1685-2014", "1685-2009"])
def test_export_and_roundtrip_acceptance_example(schema_version):
    project = Project.load(ACCEPTANCE_RTLIS)
    xml_text = export_project_ipxact(project, schema_version=schema_version)

    root = ET.fromstring(xml_text)
    expected_ns = IPXACT_2014_NS if schema_version == "1685-2014" else IPXACT_2009_NS
    assert root.tag == f"{{{expected_ns}}}component"
    assert "verilogSource" in xml_text
    assert "acceptance_top.v" in xml_text

    parsed = parse_ipxact_xml(xml_text)
    assert parsed.schema_version == schema_version
    assert parsed.vlnv == IpxactVlnv("soc.composer", "soc", "acceptance_top", "1.0")
    assert len(parsed.ports) == len(project.top_ports)
    for port in parsed.ports:
        expected = project.top_ports[port.port_name]
        assert port.direction == expected.direction
        assert port.width == expected.width

    bus_names = {bi.bus_type.name: bi for bi in parsed.bus_interfaces}
    assert {"APB4", "sram", "fifo"} <= bus_names.keys()
    assert bus_names["APB4"].mode == "slave"
    assert bus_names["sram"].mode == "slave"
    assert bus_names["fifo"].mode == "slave"
    assert bus_names["sram"].port_maps["ADDR"] == "sram_addr"
    assert bus_names["fifo"].port_maps["DIN"] == "fifo64_din"


@pytest.mark.parametrize("schema_version", ["1685-2014", "1685-2009"])
def test_roundtrip_custom_project_with_params_axis_and_nonzero_lsb(schema_version):
    project = Project(
        "CustomSoC",
        settings=ProjectSettings(top_module_name="stream_bridge", wrapper_language="sv"),
    )
    project.top_parameters = [
        ParameterInfo(name="DATA_WIDTH", default_value="64", value_int=64),
        ParameterInfo(name="ID_WIDTH", default_value="4", value_int=4),
    ]
    project.add_top_port("aclk", "INPUT", width=1)
    project.add_top_port("m_axis_tdata", "OUTPUT", width=64)
    project.add_top_port("m_axis_tvalid", "OUTPUT", width=1)
    project.add_top_port("m_axis_tready", "INPUT", width=1)
    project.add_top_port("m_axis_tlast", "OUTPUT", width=1)
    project.add_top_port("slice_bus", "INPUT", width=8, range="[15:8]")

    xml_text = export_project_ipxact(
        project,
        vendor="acme.io",
        library="bridges",
        version="3.0",
        schema_version=schema_version,
        wrapper_file="rtl/stream_bridge.sv",
        description="AXI4-Stream bridge top",
    )
    parsed = parse_ipxact_xml(xml_text)

    assert parsed.vlnv == IpxactVlnv("acme.io", "bridges", "stream_bridge", "3.0")
    assert parsed.description == "AXI4-Stream bridge top"
    assert parsed.parameters == {"DATA_WIDTH": "64", "ID_WIDTH": "4"}
    assert parsed.rtl_files == ["rtl/stream_bridge.sv"]

    ports = {p.port_name: p for p in parsed.ports}
    assert ports["slice_bus"].width == 8
    assert ports["slice_bus"].range == "[15:8]"
    assert ports["aclk"].width == 1 and ports["aclk"].range == ""

    assert len(parsed.bus_interfaces) == 1
    axis = parsed.bus_interfaces[0]
    assert axis.name == "m_axis"
    assert axis.mode == "master"
    assert axis.bus_type == IpxactVlnv("amba.com", "AMBA4", "AXI4Stream", "r0p0_0")
    assert axis.port_maps == {
        "TDATA": "m_axis_tdata",
        "TLAST": "m_axis_tlast",
        "TREADY": "m_axis_tready",
        "TVALID": "m_axis_tvalid",
    }


def test_export_module_ipxact_roundtrip():
    module = ModuleDefinition(
        module_name="dma_core",
        source_file="rtl/dma_core.sv",
        parameters=[ParameterInfo(name="AW", default_value="32", value_int=32)],
        ports=[
            PortInfo(port_name="clk", direction=PortDirection.INPUT, width=1),
            PortInfo(port_name="paddr", direction=PortDirection.INPUT, width=12, range="[11:0]"),
            PortInfo(port_name="psel", direction=PortDirection.INPUT, width=1),
            PortInfo(port_name="pwrite", direction=PortDirection.INPUT, width=1),
            PortInfo(port_name="pwdata", direction=PortDirection.INPUT, width=32, range="[31:0]"),
            PortInfo(port_name="prdata", direction=PortDirection.OUTPUT, width=32, range="[31:0]"),
            PortInfo(port_name="pready", direction=PortDirection.OUTPUT, width=1),
        ],
    )
    xml_text = export_module_ipxact(module, vendor="demo", library="ip", version="1.2")
    comp = parse_ipxact_xml(xml_text)
    rebuilt = ipxact_to_module_info(comp)

    assert comp.vlnv == IpxactVlnv("demo", "ip", "dma_core", "1.2")
    assert comp.rtl_files == ["rtl/dma_core.sv"]
    assert len(comp.bus_interfaces) == 1
    assert comp.bus_interfaces[0].mode == "slave"
    assert rebuilt.module_name == "dma_core"
    assert [(p.port_name, p.direction, p.width) for p in rebuilt.ports] == [
        (p.port_name, p.direction, p.width) for p in module.ports
    ]
    assert {p.name: p.value_int for p in rebuilt.parameters} == {"AW": 32}


def test_edge_cases_and_error_handling():
    with pytest.raises(ValueError, match="Malformed IP-XACT XML"):
        parse_ipxact_xml("<ipxact:component><unclosed>")

    with pytest.raises(ValueError, match="Empty IP-XACT XML"):
        parse_ipxact_xml("   \n  ")

    with pytest.raises(ValueError, match="expected <component>"):
        parse_ipxact_xml(
            '<ipxact:design xmlns:ipxact="http://www.accellera.org/XMLSchema/IPXACT/1685-2014"/>'
        )

    empty_project = Project("Empty", settings=ProjectSettings(top_module_name="empty_top"))
    with pytest.raises(ValueError, match="Unsupported IP-XACT schema_version"):
        export_project_ipxact(empty_project, schema_version="1685-1999")  # type: ignore[arg-type]

    # Empty ports round-trip cleanly.
    empty_xml = export_project_ipxact(empty_project)
    empty_comp = parse_ipxact_xml(empty_xml)
    assert empty_comp.ports == []
    assert empty_comp.bus_interfaces == []

    # Namespace-agnostic XML with negative bounds, [15:8], [0:0], $clog2, and unresolvable/cyclic params.
    edge_xml = """<component>
      <vendor>v</vendor><library>l</library><name>edge_ip</name><version>1</version>
      <parameters>
        <parameter><name>DEPTH</name><value>16</value></parameter>
        <parameter><name>LOOP_A</name><value>LOOP_B + 1</value></parameter>
        <parameter><name>LOOP_B</name><value>LOOP_A + 1</value></parameter>
      </parameters>
      <model>
        <ports>
          <port><name>bit_explicit</name><wire><direction>in</direction>
            <vectors><vector><left>0</left><right>0</right></vector></vectors></wire></port>
          <port><name>neg_lsb</name><wire><direction>out</direction>
            <vectors><vector><left>3</left><right>-4</right></vector></vectors></wire></port>
          <port><name>nonzero_lsb</name><wire><direction>in</direction>
            <vectors><vector><left>15</left><right>8</right></vector></vectors></wire></port>
          <port><name>asc_vec</name><wire><direction>in</direction>
            <vectors><vector><left>0</left><right>7</right></vector></vectors></wire></port>
          <port><name>clog_addr</name><wire><direction>in</direction>
            <vectors><vector><left>$clog2(DEPTH) - 1</left><right>0</right></vector></vectors></wire></port>
          <port><name>bad_param</name><wire><direction>in</direction>
            <vectors><vector><left>UNKNOWN_W - 1</left><right>0</right></vector></vectors></wire></port>
          <port><name>cyclic_param</name><wire><direction>in</direction>
            <vectors><vector><left>LOOP_A</left><right>0</right></vector></vectors></wire></port>
        </ports>
      </model>
    </component>"""
    comp = parse_ipxact_xml(edge_xml)
    ports = {p.port_name: p for p in comp.ports}
    assert ports["bit_explicit"].width == 1 and ports["bit_explicit"].range == ""
    assert ports["neg_lsb"].width == 8 and ports["neg_lsb"].range == "[3:-4]"
    assert ports["nonzero_lsb"].width == 8 and ports["nonzero_lsb"].range == "[15:8]"
    assert ports["asc_vec"].width == 8 and ports["asc_vec"].range == "[0:7]"
    assert ports["clog_addr"].width == 4 and ports["clog_addr"].range == "[3:0]"
    assert ports["bad_param"].width == 1
    assert ports["cyclic_param"].width == 1
    assert len(comp.warnings) == 2
