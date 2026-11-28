"""design"""
from idfhub.common import idf, CONF

from idfhub.idf_autocomplete.v24_1_0.idf_helpers_short import (
    DesignspecificationOutdoorair, DesignspecificationOutdoorairMeta,
)

from idfhub.idf_autocomplete.v24_1_0.idf_types_short import (
    DesignspecificationOutdoorairType,
)

def design_specification_oa(zone_name):
    """get or create the design specification outdoor air object
    for the zone"""
    zone_conf = CONF.get(zone_name, {})
    name = f"{zone_name}_design_spec_oa"
    design_spec = idf.getobject(
        DesignspecificationOutdoorairMeta.idf_name,
        name
    )
    if design_spec:
        return design_spec
    # other methods : Flow/Person
    return DesignspecificationOutdoorair(
        idf,
        **DesignspecificationOutdoorairType(
            Name=name,
            Outdoor_Air_Method=zone_conf.get(
                "Outdoor_Air_Method", "Flow/Zone"
            ),
            Outdoor_Air_Flow_per_Person=zone_conf.get(
                "Outdoor_Air_Flow_per_Person", 0.007
            ),
            Outdoor_Air_Flow_per_Zone=zone_conf.get(
                "Outdoor_Air_Flow_per_Zone", 0.1
            )
        )
    )
