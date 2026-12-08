# Update Surveyed Pipes

An ArcMap 10.8 Python toolbox that fills elevation and diameter attributes on already-digitized pipe and culvert lines by matching their endpoints to surveyed points and CAD (DWG) points.

## What does it do?

After you digitize a pipe or culvert as a line, this tool checks its **first vertex** and **last vertex**:

- **First vertex = inlet** → writes its elevation to `Z_Inflow`.
- **Last vertex = outlet** → writes its elevation to `Z_Outflow`.
- Finds the nominal diameter (DN) near either endpoint and writes it to `Dia_mm`.

It uses survey points as the preferred source for endpoint elevations, with DWG points as a fallback. For diameter, it prefers the DWG point label/field and can use the survey point DN field as a fallback.

The tool updates the existing pipe shapefile **in place**. It does not digitize lines, create new pipe features, or create the target fields.

## Tool screenshot

The screenshot below shows the tool's input parameters in ArcMap.

![Update Digitized Pipe Attributes tool parameters](screenshots/tool-parameters.png)

## Inputs

| Parameter | Purpose |
|---|---|
| Pipe and culvert polyline shapefile | The lines to update. Required fields: `Z_Inflow`, `Z_Outflow`, and `Dia_mm`. |
| DWG survey file | CAD drawing containing a `Point` feature class with elevation and optional DN/diameter attributes. |
| Survey point shapefile or layer | Surveyed point locations and their elevation field; optionally a DN fallback field. |
| DWG Point elevation field | CAD point attribute containing elevation. |
| Survey point elevation field | Survey point attribute containing elevation. |
| DWG Point diameter or DN text field | Optional CAD attribute with a diameter or DN label. |
| Survey point DN fallback field | Optional survey attribute used when a DN value is not available in the DWG. |
| Endpoint search distance (metres) | Maximum matching distance from each line endpoint. Default: `0.02 m`. |
| DWG coordinate system if undefined | Coordinate system to use when the DWG Point feature class has no defined spatial reference. |

## Important behavior and checks

- Digitize in the intended direction: **inlet first, outlet last**.
- The pipe shapefile must have a defined **projected coordinate system**.
- The survey points must have a defined coordinate system. If CAD and target data use different geographic datums, reproject the survey data to the pipe coordinate system before matching.
- The tool uses the nearest point within the search distance. Ambiguous nearby points, missing matches, or conflicting DN values are reported as warnings.
- If both ends match the same elevation point, the tool avoids writing those endpoint elevations.
- If an outflow elevation is higher than the inflow elevation, it reports a warning for review.
- Existing values are only changed when a valid match is found; unmatched values are left as they are.

## Requirements

- ArcGIS Desktop / ArcMap 10.8
- ArcPy available in the ArcMap Python environment
- A projected pipe/culvert polyline shapefile with numeric fields `Z_Inflow`, `Z_Outflow`, and `Dia_mm`

## How to use

1. Copy `Update_Surveyed_Pipes.pyt` into a folder accessible to ArcMap.
2. In ArcMap, add the toolbox: **Catalog → Toolboxes → Add Toolbox**.
3. Open **Surveyed Pipes and Culverts → Update Digitized Pipe Attributes**.
4. Select the pipe shapefile, DWG, survey points, and the appropriate fields.
5. Set the endpoint search distance and check the coordinate systems.
6. Save your digitizing edits before running the tool.
7. Run it and review ArcMap geoprocessing warnings/messages.

**Back up the target shapefile before running:** the tool writes directly to the input data.
