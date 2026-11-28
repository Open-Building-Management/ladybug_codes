""""hvac generator"""
import os

from eppy.bunch_subclass import EpBunch

from idfhub.hvac import (
    PLANT, DEMAND, SUPPLY,
    EPApi, EPValues,
    add_plantloop,
    create_pipe
)
# autocompletion use
from idfhub.idf_autocomplete.v24_1_0.idf_helpers_short import (
    Timestep, SizingperiodDesignday, Runperiod, RunperiodMeta, Version, Simulationcontrol,
    Building, Globalgeometryrules,
    SizingParameters, SizingZone, SizingPlant, SizingSystem,
    ZonehvacEquipmentconnections,
    OutputEnergymanagementsystem,
    OutputVariabledictionary,
    OutputTableSummaryreports, OutputcontrolTableStyle,
    OutputVariable, OutputSqlite,
    FluidpropertiesGlycolconcentration,FluidpropertiesGlycolconcentrationMeta,
    ZonehvacIdealloadsairsystem
)
from idfhub.idf_autocomplete.v24_1_0.idf_types_short import (
    TimestepType, SizingperiodDesigndayType, RunperiodType, VersionType, SimulationcontrolType,
    BuildingType, GlobalgeometryrulesType,
    SizingParametersType, SizingZoneType, SizingPlantType, SizingSystemType,
    ZonehvacEquipmentconnectionsType,
    OutputEnergymanagementsystemType,
    OutputVariabledictionaryType,
    OutputTableSummaryreportsType, OutputcontrolTableStyleType,
    OutputVariableType, OutputSqliteType,
    FluidpropertiesGlycolconcentrationType,
    ZonehvacIdealloadsairsystemType
)

from idfhub.common import (
    idf, get_logger,
    BUILDING_NAME, PROJECT_NAME,
    CONF, ZONES, LOOPS, AIRLOOPS,
    EQUIPMENTS,
    SCHEDULES,
    RUN_PERIOD
)

from idfhub.hvac24_1_0 import (
    loops, equipments, kits, controllers,
    schedule_typelimits,
    resolve_side,
    pump,
    adjust_nodes_branch, operation_list_scheme,
    schedule_objects, zone_control,
    gas_boiler,
    zone_list
)
from idfhub.hvac24_1_0_airloops import add_airloop, cv_no_reheat, oa_mixer
from idfhub.hvac24_1_0_coils import coil_system_cooling_dx
from idfhub.hvac24_1_0_design import design_specification_oa
from idfhub.hvac24_1_0_fan import fan
from idfhub.hvac24_1_0_exchanger import heat_exchanger
from idfhub.hvac24_1_0_geoexchanger import (
    ground_temperature,
    vertical_geoexchanger,
)

from idfhub.hvac24_1_0_heatpump import (
    water_to_water_heatpump,
    air_to_water_heatpump_eir
)
from idfhub.hvac24_1_0_hydronic_cooling import fcu_cooling
from idfhub.hvac24_1_0_photovoltaic import PV_plant
from idfhub.hvac24_1_0_radiant import baseboards
from idfhub.hvac24_1_0_secondary import initialise_sensors, control, compute
from idfhub.hvac24_1_0_setpoints import oa_reset, constant_set_point, airloop_setpoint

FORMAT = (
    '%(asctime)s | %(levelname).1s | '
    '%(name)s:%(lineno)d | '
    '%(message)s'
)

LOGGER = get_logger(log_format=FORMAT)


MESSAGE = f"idf hvac injection for energyplus {idf.idd_version}"
LOGGER.info(MESSAGE)

EP_SIM_PATH = "ep_simulations"
SOIL = "soil"
WATER_HEATING = "water_heating"
WATER_LAW = "water_law"
CONSTANT = "constant"
BOREHOLE = "borehole"
PUMP = "pump"
PIPE = "pipe"
HP = "hp"
HPWTW = "hpwtw"
HPATW = "hpatw"
BOILER = "boiler"
EXCHANGER = "HX"
FCU = "fcu"
FAN = "fan"
CV_NO_REHEAT = "cv_no_reheat"
OA_MIXER = "oa_mixer"
COIL_SYSTEM = "coil_system"
COOLING_DX = "cooling_dx"
BASEBOARDS = "baseboards"
IDEAL = "ideal"

USE_AIR = {"return": 0, "exhaust": 0}

zone_equipments: dict[str, list] = {}
air_nodes: dict[str, dict[str, str]] = {}
air_zone_splitters: dict[str, EpBunch] = {}
air_zone_mixers: dict[str, EpBunch] = {}


class Outputs:
    """outputs management"""
    def __init__(self, frequency="Timestep"):
        """initialise"""
        self.frequency = frequency
        self.key="*"

    def set_frequency(self, frequency):
        """set the frequency"""
        self.frequency = frequency

    def set_key(self, key):
        """set the key"""
        self.key = key

    def add_variable(self, variable_name):
        """add a variable to the ep output"""
        OutputVariable(
            idf,
            **OutputVariableType(
                Key_Value=self.key,
                Variable_Name=variable_name,
                Reporting_Frequency=self.frequency
            )
        )


def add_variable(variable_name, key="*"):
    """add a variable to the ep output
    with a reporting frequency fixed to Timestep"""
    OutputVariable(
        idf,
        **OutputVariableType(
            Key_Value=key,
            Variable_Name=variable_name,
            Reporting_Frequency="Timestep"
        )
    )


def generate_zone_equipment(equipment_name: str, zone_name: str):
    """generate zone equipments for a zone"""
    zone_equipment = None
    if BASEBOARDS in equipment_name:
        zone_equipment = baseboards(equipment_name, zone_name)
        equipments[equipment_name] = zone_equipment
    if CV_NO_REHEAT in equipment_name:
        air_terminal, zone_equipment = cv_no_reheat(
            equipment_name,
            zone_air_inlet_node=air_nodes[zone_name]["air_inlet_node"]
        )
        USE_AIR["return"] = 1
        equipments[equipment_name] = air_terminal
    if FCU in equipment_name:
        coil_cooling_water, zone_equipment = fcu_cooling(
            equipment_name,
            zone_air_inlet_node=air_nodes[zone_name]["air_inlet_node"],
            zone_air_exhaust_node=air_nodes[zone_name]["air_exhaust_node"]
        )
        USE_AIR["exhaust"] = 1
        equipments[equipment_name] = coil_cooling_water
    if IDEAL in equipment_name:
        design_spec = design_specification_oa(zone_name)
        zone_equipment = ZonehvacIdealloadsairsystem(
            idf,
            **ZonehvacIdealloadsairsystemType(
                Name=equipment_name,
                Zone_Supply_Air_Node_Name=air_nodes[zone_name]["air_inlet_node"],
                Design_Specification_Outdoor_Air_Object_Name=design_spec.Name
            )
        )
        USE_AIR["return"] = 1
    if zone_equipment:
        zone_equipments[zone_name].append(zone_equipment)


def generate_equipment(equipment_name) -> bool:
    """generate equipment from the name declared in the yml"""
    if OA_MIXER in equipment_name:
        elements = oa_mixer(equipment_name)
        equipments[equipment_name] = elements[0]
        if len(elements) == 2:
            controllers[equipment_name] = elements[1]
        return True
    if COIL_SYSTEM in equipment_name:
        if COOLING_DX in equipment_name:
            kit = coil_system_cooling_dx(equipment_name)
            if kit:
                kits[equipment_name] = kit
        return True
    if FAN in equipment_name:
        equipments[equipment_name] = fan(equipment_name)
        return True
    if PUMP in equipment_name:
        pump_type = "constant"
        if "variable" in equipment_name:
            pump_type = "variable"
        equipments[equipment_name] = pump(equipment_name, pump_type=pump_type)
        return True
    if PIPE in equipment_name:
        pipe = create_pipe(
            idf,
            name=equipment_name,
            inlet_node_name=f"{equipment_name}_inlet_node",
            outlet_node_name=f"{equipment_name}_outlet_node"
        )
        equipments[equipment_name] = pipe
        return True
    if BOREHOLE in equipment_name:
        borehole = vertical_geoexchanger(equipment_name)
        equipments[equipment_name] = borehole
        return True
    if HPWTW in equipment_name:
        hpwtw = water_to_water_heatpump(equipment_name)
        equipments[equipment_name] = hpwtw
        return True
    if HPATW in equipment_name:
        hpatw = air_to_water_heatpump_eir(equipment_name)
        equipments[equipment_name] = hpatw
        return True
    if BOILER in equipment_name:
        boiler = gas_boiler(equipment_name)
        equipments[equipment_name] = boiler
        return True
    if EXCHANGER in equipment_name:
        exchanger = heat_exchanger(equipment_name)
        equipments[equipment_name] = exchanger
        return True
    if "PV" in equipment_name:
        PV_plant(equipment_name)
        return True
    return False


def generate_equipments():
    """generate all equipments"""
    for equipment_name in EQUIPMENTS:
        if not generate_equipment(equipment_name):
            # zone equipment
            try:
                zone_name = equipment_name.split("_")[-1]
            except IndexError:
                zone_name = None
            if zone_name in ZONES:
                generate_zone_equipment(equipment_name, zone_name)


def basic_zone_sizing(zone_name: str):
    """basic zone sizing"""
    zone_conf = CONF.get(zone_name, {})
    design_spec = design_specification_oa(zone_name)
    # other methods : TemperatureDifference
    SizingZone(
        idf,
        **SizingZoneType(
            Zone_or_ZoneList_Name=zone_name,
            Zone_Cooling_Design_Supply_Air_Temperature_Input_Method="SupplyAirTemperature",
            Zone_Cooling_Design_Supply_Air_Temperature=14,
            Zone_Cooling_Design_Supply_Air_Humidity_Ratio=0.008,
            Zone_Heating_Design_Supply_Air_Temperature_Input_Method="SupplyAirTemperature",
            Zone_Heating_Design_Supply_Air_Temperature=40,
            Zone_Heating_Design_Supply_Air_Humidity_Ratio=0.008,
            Design_Specification_Outdoor_Air_Object_Name=design_spec.Name,
            Cooling_Design_Air_Flow_Method=zone_conf.get(
                "Cooling_Design_Air_Flow_Method", "DesignDay"
            ),
            Cooling_Design_Air_Flow_Rate=zone_conf.get(
                "Cooling_Design_Air_Flow_Rate", 0.6
            )
        )
    )


def add_equipment_variables():
    """add variables for the declared equipments"""
    runperiod = idf.getobject(
        RunperiodMeta.idf_name,
        "run period"
    )
    frequency = "Timestep"
    nb_years = runperiod["End_Year"] - runperiod["Begin_Year"]
    if nb_years >= 10:
        frequency = "Daily"
    if "force_frequency" in CONF:
        frequency = CONF["force_frequency"]
    yml_out = Outputs(frequency)
    std_out = Outputs()

    for equipment_name in EQUIPMENTS:
        std_out.set_key(equipment_name)
        if COIL_SYSTEM in equipment_name and COOLING_DX in equipment_name:
            std_out.add_variable("Cooling Coil Total Cooling Rate")
        if PUMP in equipment_name:
            yml_out.add_variable("Pump Electricity Rate")
        if BOREHOLE in equipment_name:
            suffix = "Ground Heat Exchanger"
            yml_out.add_variable(f"{suffix} Heat Transfer Rate")
            yml_out.add_variable(f"{suffix} Inlet Temperature")
            yml_out.add_variable(f"{suffix} Outlet Temperature")
            yml_out.add_variable(f"{suffix} Average Borehole Temperature")
        if HP in equipment_name:
            suffix = "Heat Pump"
            yml_out.add_variable(f"{suffix} Load Side Outlet Temperature")
            yml_out.add_variable(f"{suffix} Load Side Inlet Temperature")
            yml_out.add_variable(f"{suffix} Source Side Outlet Temperature")
            yml_out.add_variable(f"{suffix} Source Side Inlet Temperature")
            yml_out.add_variable(f"{suffix} Source Side Mass Flow Rate")
            yml_out.add_variable(f"{suffix} Electricity Rate")
            yml_out.add_variable(f"{suffix} Load Side Heat Transfer Rate")
            yml_out.add_variable(f"{suffix} Source Side Heat Transfer Rate")
        if BOILER in equipment_name:
            suffix = "Boiler"
            std_out.add_variable(f"{suffix} Heating Rate")
            std_out.add_variable(f"{suffix} Inlet Temperature")
            std_out.add_variable(f"{suffix} Outlet Temperature")
            std_out.add_variable(f"{suffix} Part Load Ratio")
        if EXCHANGER in equipment_name:
            suffix = "Fluid Heat Exchanger"
            std_out.add_variable(f"{suffix} Heat Transfer Rate")
            std_out.add_variable(f"{suffix} Loop Supply Side Mass Flow Rate")
            std_out.add_variable(f"{suffix} Loop Supply Side Inlet Temperature")
            std_out.add_variable(f"{suffix} Loop Supply Side Outlet Temperature")
            std_out.add_variable(f"{suffix} Loop Demand Side Mass Flow Rate")
            std_out.add_variable(f"{suffix} Loop Demand Side Inlet Temperature")
            std_out.add_variable(f"{suffix} Loop Demand Side Outlet Temperature")
        if FCU in equipment_name:
            #add_variable("Heating Coil Heating Rate")
            std_out.add_variable("Cooling Coil Total Cooling Rate")
            std_out.add_variable("Cooling Coil Sensible Cooling Rate")
            std_out.add_variable("Cooling Coil Wetted Area Fraction")
            std_out.add_variable("Fan Electricity Rate")
            std_out.add_variable("Fan Coil Fan Electricity Rate")
            std_out.add_variable("Fan Coil Heating Rate")
            std_out.add_variable("Fan Coil Total Cooling Rate")
            std_out.add_variable("Fan Coil Fan Speed Level")
        if FAN in equipment_name:
            std_out.add_variable("Fan Electricity Rate")
            std_out.add_variable("Fan Air Mass Flow Rate")
        if "baseboard" in equipment_name:
            std_out.add_variable("Baseboard Total Heating Rate")
            std_out.add_variable("Baseboard Water Inlet Temperature")
            std_out.add_variable("Baseboard Water Outlet Temperature")
        if IDEAL in equipment_name:
            suffix = "Zone Ideal Loads Supply Air Total"
            std_out.add_variable(f"{suffix} Heating Rate")
            std_out.add_variable(f"{suffix} Cooling Rate")


Timestep(
    idf,
    **TimestepType(
        Number_of_Timesteps_per_Hour=6
    )
)
Version(idf, **VersionType())

Simulationcontrol(
    idf,
    **SimulationcontrolType(
        Do_Zone_Sizing_Calculation="Yes",
        Do_Plant_Sizing_Calculation="Yes",
        Do_System_Sizing_Calculation="Yes",
        Do_HVAC_Sizing_Simulation_for_Sizing_Periods="Yes",
        Maximum_Number_of_HVAC_Sizing_Simulation_Passes=2
    )
)

winter_dd = CONF.get("design_days", {}).get("heating", {})
summer_dd = CONF.get("design_days", {}).get("cooling", {})
SizingperiodDesignday(
    idf,
    **SizingperiodDesigndayType(
        Name="winter_design_day",
        Month=1,
        Day_of_Month=1,
        Day_Type=EPValues.WINTER_DESIGN_DAY,
        Maximum_DryBulb_Temperature=winter_dd.get(
            "Maximum_DryBulb_Temperature", -5
        ),
        Daily_DryBulb_Temperature_Range=winter_dd.get(
            "Daily_DryBulb_Temperature_Range", 0
        ),
        Wind_Speed=0,
        Wind_Direction=0,
        Wetbulb_or_DewPoint_at_Maximum_DryBulb=winter_dd.get(
            "Wetbulb_or_DewPoint_at_Maximum_DryBulb", -10
        ),
        Humidity_Condition_Type="DewPoint"
    )
)

SizingperiodDesignday(
    idf,
    **SizingperiodDesigndayType(
        Name="summer_design_day",
        Month=7,
        Day_of_Month=21,
        Day_Type=EPValues.SUMMER_DESIGN_DAY,
        Maximum_DryBulb_Temperature=summer_dd.get(
            "Maximum_DryBulb_Temperature", 38
        ),
        Daily_DryBulb_Temperature_Range=summer_dd.get(
            "Daily_DryBulb_Temperature_Range", 10
        ),
        Wind_Speed=2,
        Wind_Direction=180,
        Wetbulb_or_DewPoint_at_Maximum_DryBulb=summer_dd.get(
            "Wetbulb_or_DewPoint_at_Maximum_DryBulb", 18
        ),
        Humidity_Condition_Type="DewPoint",
        Barometric_Pressure=101325
    )
)

Runperiod(
    idf,
    **RunperiodType(
        Name="run period",
        Begin_Month=RUN_PERIOD["Begin_Month"],
        Begin_Day_of_Month=RUN_PERIOD["Begin_Day_of_Month"],
        Begin_Year=RUN_PERIOD["Begin_Year"],
        End_Month=RUN_PERIOD["End_Month"],
        End_Day_of_Month=RUN_PERIOD["End_Day_of_Month"],
        End_Year=RUN_PERIOD["End_Year"],
        Use_Weather_File_Holidays_and_Special_Days="No",
        Use_Weather_File_Daylight_Saving_Period="No"
    )
)
SizingParameters(
    idf,
    **SizingParametersType(
        Heating_Sizing_Factor=1.25,
        Cooling_Sizing_Factor=1.15
    )
)
Building(
    idf,
    **BuildingType(
        Name=CONF["building_name"],
        Terrain=CONF.get("Terrain", "Suburbs"),
        North_Axis=CONF.get("North_Axis", 0),
        Loads_Convergence_Tolerance_Value=0.04,
        Temperature_Convergence_Tolerance_Value=0.4
    )
)
Globalgeometryrules(
    idf,
    **GlobalgeometryrulesType(
        Starting_Vertex_Position="UpperLeftCorner",
        Vertex_Entry_Direction="Counterclockwise",
        Coordinate_System="Relative"
    )
)

# typelimits
schedule_typelimits(EPValues.TEMPERATURE, unit_type=EPValues.TEMPERATURE)
# honeybee (utilisé dans generate_geometry) crée un schedule constant appelé Always On
# Always On utilise le typelimits Fractional, mais honeybee ne l'initialise pas ??
schedule_typelimits(EPValues.FRACTIONAL, lower_limit=0, upper_limit=1)
# Control types are integers:
# 0 - Uncontrolled (floating, no thermostat),
# 1 = ThermostatSetpoint:SingleHeating,
# 2 = ThermostatSetpoint:SingleCooling,
# 3 = ThermostatSetpoint:SingleHeatingOrCooling,
# 4 = ThermostatSetpoint:DualSetpoint
schedule_typelimits(
    EPValues.CONTROL_TYPES,
    lower_limit=0, upper_limit=4,
    numeric_type=EPValues.DISCRETE
)


#------------------------------------------------------------------------------
# Schedules and zone controls
#------------------------------------------------------------------------------
schedules = schedule_objects(SCHEDULES)
zone_control(
    schedules,
    ZONES
)


#------------------------------------------------------------------------------
# Air Loops
#------------------------------------------------------------------------------
for airloop in AIRLOOPS:
    air_splitter, air_mixer, air_loop = add_airloop(airloop)
    loops[airloop] = air_loop
    air_zone_splitters[airloop] = air_splitter
    air_zone_mixers[airloop] = air_mixer
    SizingSystem(
        idf,
        **SizingSystemType(
            AirLoop_Name=airloop,
            Preheat_Design_Temperature=7,
            Preheat_Design_Humidity_Ratio=0.008,
            Precool_Design_Temperature=12.8,
            Precool_Design_Humidity_Ratio=0.008,
            Central_Cooling_Design_Supply_Air_Temperature=12.8,
            Central_Heating_Design_Supply_Air_Temperature=40,
        )
    )

#------------------------------------------------------------------------------
# Plant Loops
#------------------------------------------------------------------------------
for loop in LOOPS:
    conf = CONF.get(loop, {})
    if SOIL in loop:
        liquid_name = "eau glycol 30pourcent"
        glycol_water_30 = idf.getobject(
            FluidpropertiesGlycolconcentrationMeta.idf_name,
            liquid_name
        )
        if glycol_water_30 is None:
            glycol_water_30 = FluidpropertiesGlycolconcentration(
                idf,
                **FluidpropertiesGlycolconcentrationType(
                    Name=liquid_name,
                    Glycol_Type="PropyleneGlycol",
                    Glycol_Concentration=0.3
                )
            )
        plant_loop = add_plantloop(idf, loop, conf)
        plant_loop.Fluid_Type = "UserDefinedFluidType"
        plant_loop.User_Defined_Fluid_Type = glycol_water_30.Name
        loops[loop] = plant_loop
        add_variable("Plant Supply Side Cooling Demand Rate", key=loop)
    if WATER_HEATING in loop:
        heating_loop = add_plantloop(idf, loop, conf)
        loops[loop] = heating_loop
    add_variable("Plant Supply Side heating Demand Rate", key=loop)

    SizingPlant(
        idf,
        **SizingPlantType(
            Plant_or_Condenser_Loop_Name=loop,
            Loop_Type=conf.get("Loop_Type", EPValues.HEATING).split("_")[0],
            Design_Loop_Exit_Temperature=conf.get(
                "Design_Loop_Exit_Temperature", 70),
            Loop_Design_Temperature_Difference=conf.get(
                "Loop_Design_Temperature_Difference", 10),
            Sizing_Option="NonCoincident",
            Zone_Timesteps_in_Averaging_Window=1,
        )
    )

for zone in ZONES:
    basic_zone_sizing(zone)
    zone_equipments[zone] = []
    air_nodes[zone] = {
        "air_inlet_node": f"{zone}_inlet_air_node",
        "air_exhaust_node": f"{zone}_exhaust_air_node",
        "air_return_node": f"{zone}_return_air_node",
        "air_node": f"{zone}_air_node"
    }

ground_temperature()

generate_equipments()

#----------------------------------------------------------------
# ZONE EQUIPMENTS DECLARATION
#----------------------------------------------------------------
for zone, equipment_list in zone_equipments.items():
    zone_equipment_list = zone_list(zone, equipment_list)
    connections = ZonehvacEquipmentconnections(
        idf,
        **ZonehvacEquipmentconnectionsType(
            Zone_Name=zone,
            Zone_Conditioning_Equipment_List_Name=zone_equipment_list.Name,
            Zone_Air_Node_Name=air_nodes[zone]["air_node"]
        )
    )
    if USE_AIR["return"] or USE_AIR["exhaust"]:
        connections["Zone_Air_Inlet_Node_or_NodeList_Name"]=air_nodes[zone]["air_inlet_node"]
    if USE_AIR["return"]:
        connections["Zone_Return_Air_Node_or_NodeList_Name"]=air_nodes[zone]["air_return_node"]
    if USE_AIR["exhaust"]:
        connections["Zone_Air_Exhaust_Node_or_NodeList_Name"]=air_nodes[zone]["air_exhaust_node"]

sensors = initialise_sensors(CONF.get("sensors", {}))
process = CONF.get("process", {})
compute(process)

controls = CONF.get("controls", {})
for control_conf in controls.values():
    sensor_name = control_conf.get("sensor")
    if not sensor_name:
        LOGGER.error("mention a sensor !")
        continue
    if sensor_name not in sensors and sensor_name not in process:
        LOGGER.error("unknown sensor")
        continue
    machines = control_conf.get("pilot", [])
    if isinstance(machines, str):
        machines = [machines]
    for machine in machines:
        if machine in equipments:
            LOGGER.debug(
                "Adding control on %s through sensor %s",
                machine, sensor_name
            )
            control(machine, sensor_name, control_conf)


for loop in LOOPS:
    setpoint = CONF[loop].get("setpoint")
    branches_descr: dict[str, list[str]]
    branches_descr = CONF[loop].get("branches", {})
    if WATER_LAW in setpoint:
        oa_reset(loop, setpoint)
    if CONSTANT in setpoint:
        constant_set_point(loop, setpoint)
    for loop_side in [PLANT, DEMAND]:
        if loop_side in branches_descr:
            adjust_nodes_branch(
                loop,
                loop_side=loop_side,
                branches_descr=branches_descr
            )
    operation_list_scheme(loop)

for loop in AIRLOOPS:
    branches_descr = CONF[loop].get("branches", {})
    if SUPPLY in branches_descr:
        adjust_nodes_branch(
            loop,
            loop_side=SUPPLY,
            branches_descr=branches_descr
        )
    terminals = CONF[loop].get("terminals", [])
    for i, name in enumerate(terminals):
        zone = name.split("_")[-1]
        side = resolve_side(name)
        terminal = equipments[name]
        inlet = f"{side}_{EPApi.INLET.node_name()}"
        outlet = f"{side}_{EPApi.OUTLET.node_name()}"
        air_zone_splitters[loop][EPApi.OUTLET.node_name(i+1)] = terminal[inlet]
        air_zone_mixers[loop][EPApi.INLET.node_name(i+1)] = air_nodes[zone]["air_return_node"]

# machine level setpoints management
# this can only to be done after all nodes and branches adjustments
for loop in loops:
    setpoints = CONF[loop].get("setpoints", [])
    machines = CONF[loop].get("operation", [])
    for i, obj_name in enumerate(machines):
        try:
            setpoint = setpoints[i]
        except IndexError:
            setpoint = None
        if setpoint is not None:
            side = resolve_side(obj_name, loop_side=PLANT)
            equipment: EpBunch|None = None
            equipment = equipments.get(obj_name)
            if equipment is None and obj_name in kits:
                for obj in kits[obj_name]:
                    if obj_name in obj.Name:
                        equipment = obj
                        break
            if equipment is None:
                continue
            outlet = equipment[f"{side}_{EPApi.OUTLET.node_name()}"]
            if WATER_LAW in setpoint:
                oa_reset(loop, setpoint, outlet)
            if loop in AIRLOOPS:
                airloop_setpoint(loop, setpoint, outlet)


#------------------------------------------------------------------------------
# OUTPUT CONFIGURATION
#------------------------------------------------------------------------------
OutputVariabledictionary(
    idf,
    **OutputVariabledictionaryType(
        Key_Field="IDF",
        Sort_Option="Unsorted"
    )
)
OutputTableSummaryreports(idf, **OutputTableSummaryreportsType(Report_1_Name="AllSummary"))
OutputcontrolTableStyle(idf, **OutputcontrolTableStyleType(Column_Separator="HTML"))
OutputEnergymanagementsystem(idf, **OutputEnergymanagementsystemType(
    Actuator_Availability_Dictionary_Reporting="Verbose",
    Internal_Variable_Availability_Dictionary_Reporting="Verbose",
    EMS_Runtime_Language_Debug_Output_Level="None"
))


# tout ce tuning des variables de sortie peut être raisonnablement fait avec IDFEditor
add_variable("Site Outdoor Air Drybulb Temperature")
add_variable("Site Outdoor Air Humidity Ratio")
add_variable("Site Outdoor Air Relative Humidity")
add_variable("Zone Air Temperature")
add_variable("Zone Air Relative Humidity")
add_variable("Zone Air Humidity Ratio")
add_variable("Zone Thermostat Heating Setpoint Temperature")
add_variable("Zone Thermostat Cooling Setpoint Temperature")
add_variable("Zone Mean Air Dewpoint Temperature")

if CONF.get("verbose"):
    add_variable("System Node Setpoint Temperature")
    add_variable("System Node Temperature")

add_equipment_variables()

add_variable("Pump Mass Flow Rate")

OutputSqlite(
    idf,
    **OutputSqliteType(
        Option_Type="SimpleAndTabular"
    )
)

BUILDING_LAST_NAME = BUILDING_NAME.split("/")[-1]

if not os.path.exists(EP_SIM_PATH):
    os.mkdir(EP_SIM_PATH)
if not os.path.exists(f"{EP_SIM_PATH}/{BUILDING_LAST_NAME}"):
    os.mkdir(f"{EP_SIM_PATH}/{BUILDING_LAST_NAME}")
if not os.path.exists(f"{EP_SIM_PATH}/{BUILDING_LAST_NAME}/{PROJECT_NAME}"):
    os.mkdir(f"{EP_SIM_PATH}/{BUILDING_LAST_NAME}/{PROJECT_NAME}")

idf_name = CONF["idf_name"] if "idf_name" in CONF else BUILDING_LAST_NAME 

final_name = f"{EP_SIM_PATH}/{BUILDING_LAST_NAME}/{PROJECT_NAME}/{idf_name}.idf"
idf.save(final_name)
