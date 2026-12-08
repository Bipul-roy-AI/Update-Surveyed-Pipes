# -*- coding: utf-8 -*-
"""ArcMap 10.8 Python toolbox. Fill attributes after digitizing inlet to outlet."""
from __future__ import division

import math
import os
import re
from collections import defaultdict

import arcpy


TARGET_NAMES = ("Z_Inflow", "Z_Outflow", "Dia_mm")
NUMBER_TYPES = ("SmallInteger", "Integer", "Single", "Double")
INPUT_TYPES = NUMBER_TYPES + ("String",)
DN_LABEL = re.compile(r"\bDN\s*[:=]?\s*(\d+(?:[.,]\d+)?)(?!\d)", re.I)
COMPOUND_DN = re.compile(
    r"\bDN\s*[:=]?\s*\d+(?:[.,]\d+)?\s*[/xX" + u"\u00d7" + r"-]\s*\d", re.I)
TIE_METRES = 0.000001


def parameter(label, name, datatype, kind="Required", direction="Input"):
    return arcpy.Parameter(displayName=label, name=name, datatype=datatype,
                           parameterType=kind, direction=direction)


def get_fields(dataset, types):
    return {field.name.lower(): field.name for field in arcpy.ListFields(dataset)
            if field.type in types}


def defaults(fields, preferred):
    return next((fields[name] for name in preferred if name in fields), None)


def select_cad_field(param, fields, preferred):
    param.filter.list = sorted(fields.values(), key=lambda name: name.lower())
    current = param.valueAsText
    if not current or current.lower() not in fields:
        param.value = defaults(fields, preferred)


def point_class(dwg):
    return os.path.join(dwg, "Point")


def required_field(fields, name, label):
    field = fields.get((name or "").lower())
    if not field:
        raise ValueError("{} is missing or has an unsupported field type.".format(label))
    return field


def number(value):
    try:
        result = float(value)
    except (ValueError, TypeError):
        try:
            result = float(value.strip().replace(",", "."))
        except (ValueError, TypeError, AttributeError):
            return None
    return result if not (math.isnan(result) or math.isinf(result)) else None


def diameter(value):
    if value is None:
        return ()
    try:
        label = unicode(value)
    except NameError:
        label = str(value)
    except UnicodeDecodeError:
        label = value.decode("utf-8", "replace")
    if COMPOUND_DN.search(label):
        return None  # A compound label cannot identify one circular diameter.
    candidates = DN_LABEL.findall(label) or [label]
    values = tuple(number(candidate) for candidate in candidates)
    if all(value is not None and value > 0 and value == int(value)
           for value in values):
        return tuple(sorted(set(int(value) for value in values)))
    return ()


class PointIndex(object):
    def __init__(self, radius, metres_per_unit):
        self.radius = radius
        self.metres_per_unit = metres_per_unit
        self.cells = defaultdict(list)

    def cell(self, x, y):
        return int(math.floor(x / self.radius)), int(math.floor(y / self.radius))

    def add(self, x, y, value, oid):
        self.cells[self.cell(x, y)].append((x, y, value, oid))

    def nearest(self, point):
        col, row = self.cell(point.X, point.Y)
        matches = []
        for i in range(col - 1, col + 2):
            for j in range(row - 1, row + 2):
                for x, y, value, oid in self.cells.get((i, j), ()):
                    distance = math.hypot(x - point.X, y - point.Y)
                    if distance <= self.radius:
                        matches.append((distance, oid, value))
        if not matches:
            return None, None
        matches.sort()
        distance, oid, value = matches[0]
        if value is None or any(other != value for dist, _, other in matches[1:]
                                if (dist - distance) * self.metres_per_unit <= TIE_METRES):
            return None, "ambiguous nearby points or diameter label"
        return (value, oid), None


def known_reference(reference):
    return getattr(reference, "type", None) in ("Projected", "Geographic")


def same_reference(left, right):
    if left.factoryCode and right.factoryCode:
        return left.factoryCode == right.factoryCode
    return left == right or left.exportToString() == right.exportToString()


def load_points(dataset, source_ref, target_ref, elevation_field, dn_field, radius):
    metres_per_unit = target_ref.metersPerUnit
    elevations = PointIndex(radius, metres_per_unit)
    diameters = PointIndex(radius, metres_per_unit)
    fields = ["OID@", "SHAPE@XY", elevation_field]
    if dn_field and dn_field not in fields:
        fields.append(dn_field)
    dn_index = fields.index(dn_field) if dn_field else None

    project = not same_reference(source_ref, target_ref)
    if project:
        source_gcs = source_ref.GCS if source_ref.type == "Projected" else source_ref
        if not same_reference(source_gcs, target_ref.GCS):
            raise ValueError("Reproject the survey source to the pipe coordinate system "
                             "before matching points from different geographic datums: "
                             "{}.".format(dataset))

    with arcpy.da.SearchCursor(dataset, fields) as cursor:
        for record in cursor:
            oid, xy, raw_elevation = record[:3]
            if not xy or number(xy[0]) is None or number(xy[1]) is None:
                continue
            x, y = xy
            if project:
                xy_projected = arcpy.PointGeometry(arcpy.Point(x, y), source_ref)
                xy_projected = xy_projected.projectAs(target_ref).firstPoint
                x, y = xy_projected.X, xy_projected.Y
            z = number(raw_elevation)
            if z is not None:
                elevations.add(x, y, z, oid)
            if dn_index is not None:
                values = diameter(record[dn_index])
                if values != ():
                    dn = values[0] if values and len(values) == 1 else None
                    diameters.add(x, y, dn, oid)
    return elevations, diameters


def match(point, primary, fallback):
    for source, index in (primary, fallback):
        hit, problem = index.nearest(point)
        if hit:
            value, oid = hit
            return value, (source, oid), None
        if problem:
            return None, None, "{} ({})".format(problem, source)
    return None, None, "no usable value within the search distance"


def pipe_values(shape, survey, cad):
    if not shape or shape.partCount != 1 or not shape.firstPoint or not shape.lastPoint:
        return None, ["empty or multipart geometry"]
    start, end = shape.firstPoint, shape.lastPoint
    if start.X == end.X and start.Y == end.Y:
        return None, ["start and end have identical coordinates"]

    elevations, elevation_ids, endpoint_diameters, diameter_problems = [], [], [], []
    notes = []
    for label, point in (("start", start), ("end", end)):
        z, source_id, issue = match(point, ("survey SHP", survey[0]), ("DWG", cad[0]))
        if issue:
            notes.append("{} elevation: {}".format(label, issue))
        elevations.append(z)
        elevation_ids.append(source_id)

        dn, _, issue = match(point, ("DWG", cad[1]), ("survey SHP", survey[1]))
        endpoint_diameters.append(dn)
        if issue:
            diameter_problems.append((label, issue))

    if elevation_ids[0] and elevation_ids[0] == elevation_ids[1]:
        elevations = [None, None]
        notes.append("both ends matched the same elevation point")
    if all(z is not None for z in elevations) and elevations[1] > elevations[0]:
        notes.append("outflow is higher than inflow; verify the digitizing direction")

    dn_values = set(value for value in endpoint_diameters if value is not None)
    if any(issue.startswith("ambiguous") for _, issue in diameter_problems):
        dn = None
        notes.extend("{} DN: {}".format(label, issue)
                     for label, issue in diameter_problems)
    elif len(dn_values) == 1:
        dn = dn_values.pop()
    elif dn_values:
        dn = None
        notes.append("start and end nominal diameters differ ({} and {} mm)".format(
            endpoint_diameters[0], endpoint_diameters[1]))
    else:
        dn = None
        notes.append("no usable DN within the search distance at either end")
    return elevations + [dn], notes


class Toolbox(object):
    def __init__(self):
        self.label = "Surveyed Pipes and Culverts"
        self.alias = "surveyedpipes"
        self.tools = [UpdateSurveyedPipes]


class UpdateSurveyedPipes(object):
    def __init__(self):
        self.label = "Update Digitized Pipe Attributes"
        self.description = (
            "Save the digitized lines and stop editing before running. The first "
            "vertex is the inlet and the last is the outlet. Updates the input "
            "shapefile in place, using the layer selection if present.")
        self.canRunInBackground = False

    def getParameterInfo(self):
        pipes = parameter("Pipe and culvert polyline shapefile", "pipes", "GPFeatureLayer")
        pipes.filter.list = ["Polyline"]
        dwg = parameter("DWG survey file", "dwg", "DEFile")
        dwg.filter.list = ["dwg"]
        survey = parameter("Survey point shapefile or layer", "survey", "GPFeatureLayer")
        survey.filter.list = ["Point"]

        cad_elev = parameter("DWG Point elevation field", "cad_elev", "GPString")
        cad_elev.filter.type = "ValueList"
        survey_elev = parameter("Survey point elevation field", "survey_elev", "Field")
        survey_elev.parameterDependencies = [survey.name]
        survey_elev.filter.list = ["Short", "Long", "Float", "Double", "Text"]
        cad_dn = parameter("DWG Point diameter or DN text field", "cad_dn",
                           "GPString", "Optional")
        cad_dn.filter.type = "ValueList"
        survey_dn = parameter("Survey point DN fallback field", "survey_dn",
                              "Field", "Optional")
        survey_dn.parameterDependencies = [survey.name]
        survey_dn.filter.list = survey_elev.filter.list

        distance = parameter("Endpoint search distance (metres)", "distance", "GPDouble")
        distance.value = 0.02
        cad_crs = parameter("DWG coordinate system if undefined", "cad_crs",
                            "GPSpatialReference", "Optional")
        updated = parameter("Updated input pipe shapefile", "updated", "GPFeatureLayer",
                            "Derived", "Output")
        updated.parameterDependencies = [pipes.name]
        updated.schema.clone = True
        return [pipes, dwg, survey, cad_elev, survey_elev, cad_dn, survey_dn,
                distance, cad_crs, updated]

    def updateParameters(self, params):
        if params[1].valueAsText and not params[1].hasBeenValidated:
            cad_points = point_class(params[1].valueAsText)
            fields = get_fields(cad_points, INPUT_TYPES) if arcpy.Exists(cad_points) else {}
            select_cad_field(params[3], fields, ("z", "elevation"))
            select_cad_field(params[5], fields, ("remark_tex", "remark_text", "dia_mm",
                                                 "diamm", "dn", "diameter"))
        if params[2].valueAsText and not params[2].hasBeenValidated:
            survey = params[2].valueAsText
            fields = get_fields(survey, INPUT_TYPES) if arcpy.Exists(survey) else {}
            for index, preferred in ((4, ("z", "elevation")), (6, ("remark_tex",))):
                current = params[index].valueAsText
                if not current or current.lower() not in fields:
                    params[index].value = defaults(fields, preferred)

    def updateMessages(self, params):
        if params[1].valueAsText and not params[1].hasError():
            cad_points = point_class(params[1].valueAsText)
            if not arcpy.Exists(cad_points):
                params[1].setErrorMessage("ArcMap could not open the DWG Point feature class.")
            elif (not known_reference(arcpy.Describe(cad_points).spatialReference)
                  and not params[8].valueAsText):
                params[8].setErrorMessage("Specify the DWG coordinate system or supply its .prj.")
        if params[7].valueAsText and not params[7].hasError():
            distance = number(params[7].valueAsText)
            if distance is None or distance <= 0:
                params[7].setErrorMessage("Enter a positive distance in metres.")

    def execute(self, params, messages):
        try:
            self.update_pipes(params, messages)
        except (ValueError, RuntimeError) as error:
            messages.addErrorMessage(str(error))
            raise arcpy.ExecuteError

    def update_pipes(self, params, messages):
        pipes, survey = params[0].valueAsText, params[2].valueAsText
        desc = arcpy.Describe(pipes)
        path = desc.catalogPath
        if not path.lower().endswith(".shp") or desc.shapeType != "Polyline":
            raise ValueError("The target must be an existing polyline shapefile.")
        target = arcpy.Describe(path).spatialReference
        if not known_reference(target) or target.type != "Projected":
            raise ValueError("The pipe shapefile needs a defined projected coordinate system.")

        fields = get_fields(pipes, NUMBER_TYPES)
        out_fields = [required_field(fields, name, "Pipe field " + name)
                      for name in TARGET_NAMES]
        field_types = {field.name: field.type for field in arcpy.ListFields(pipes)}
        if any(field_types[name] not in ("Single", "Double") for name in out_fields[:2]):
            raise ValueError("Z_Inflow and Z_Outflow must support decimal elevations.")

        with arcpy.da.SearchCursor(pipes, ["OID@"]) as cursor:
            if next(cursor, None) is None:
                messages.addWarningMessage("No pipe lines to update. Draw and save the lines "
                                           "in the input shapefile, then run this tool.")
                params[9].value = pipes
                return

        dwg = point_class(params[1].valueAsText)
        cad_fields = get_fields(dwg, INPUT_TYPES)
        survey_fields = get_fields(survey, INPUT_TYPES)
        cad_z = required_field(cad_fields, params[3].valueAsText, "DWG elevation field")
        survey_z = required_field(survey_fields, params[4].valueAsText, "Survey elevation field")
        cad_dn = params[5].valueAsText
        survey_dn = params[6].valueAsText
        cad_dn = required_field(cad_fields, cad_dn, "DWG diameter field") if cad_dn else None
        survey_dn = (required_field(survey_fields, survey_dn, "Survey point DN fallback field")
                     if survey_dn else None)
        if not cad_dn and not survey_dn:
            messages.addWarningMessage("Choose a DWG diameter field or a survey point DN "
                                       "fallback field to update Dia_mm.")

        survey_ref = arcpy.Describe(survey).spatialReference
        if not known_reference(survey_ref):
            raise ValueError("Define the survey point shapefile's coordinate system.")
        cad_ref = arcpy.Describe(dwg).spatialReference
        if not known_reference(cad_ref):
            cad_ref = params[8].value
            if not known_reference(cad_ref) and params[8].valueAsText:
                cad_ref = arcpy.SpatialReference()
                cad_ref.loadFromString(params[8].valueAsText)
            if not known_reference(cad_ref):
                raise ValueError("Specify the DWG coordinate system or supply its .prj.")

        distance = number(params[7].valueAsText)
        if distance is None or distance <= 0:
            raise ValueError("Enter a positive search distance in metres.")
        radius = distance / target.metersPerUnit
        cad_points = load_points(dwg, cad_ref, target, cad_z, cad_dn, radius)
        survey_points = load_points(survey, survey_ref, target, survey_z, survey_dn, radius)

        checked, updated = 0, 0
        counts = [0, 0, 0]
        editor = arcpy.da.Editor(os.path.dirname(path))
        editor.startEditing(False, False)
        try:
            editor.startOperation()
            try:
                changes = {}
                with arcpy.da.SearchCursor(pipes, ["OID@", "SHAPE@"] + out_fields) as cursor:
                    for row in cursor:
                        oid, shape = row[:2]
                        old_values = row[2:]
                        checked += 1
                        values, notes = pipe_values(shape, survey_points, cad_points)
                        for note in notes:
                            messages.addWarningMessage("Pipe OID {} - {}".format(oid, note))
                        if values is None:
                            continue
                        updates = [(index + 1, value) for index, value in enumerate(values)
                                   if value is not None and old_values[index] != value]
                        if updates:
                            changes[oid] = updates
                if changes:
                    with arcpy.da.UpdateCursor(pipes, ["OID@"] + out_fields) as cursor:
                        for row in cursor:
                            updates = changes.pop(row[0], None)
                            if updates is None:
                                continue
                            for index, value in updates:
                                row[index] = value
                                counts[index - 1] += 1
                            cursor.updateRow(row)
                            updated += 1
                if changes:
                    raise RuntimeError("The target row set changed during the update.")
            except BaseException:
                editor.abortOperation()
                raise
            editor.stopOperation()
            editor.stopEditing(True)
        except BaseException:
            if editor.isEditing:
                editor.stopEditing(False)
            raise

        params[9].value = pipes
        messages.addMessage("Checked {} pipe(s) and updated {} in place.".format(checked, updated))
        messages.addMessage("Changed fields: Z_Inflow {}, Z_Outflow {}, Dia_mm {}.".format(*counts))
