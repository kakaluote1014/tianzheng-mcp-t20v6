using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using Newtonsoft.Json.Linq;

namespace TzBridge
{
    /// <summary>
    /// Reads AutoCAD & Tianzheng entity metadata + native DXF group codes via acdbEntGet
    /// completely in-process (zero external COM, zero temporary AutoLISP files).
    /// </summary>
    internal static class DxfReader
    {
        [StructLayout(LayoutKind.Sequential)]
        private struct AdsName
        {
            public long A;
            public long B;
        }

        [DllImport("acdb23.dll", CallingConvention = CallingConvention.Cdecl,
            EntryPoint = "?acdbGetAdsName@@YA?AW4ErrorStatus@Acad@@AEAY01_JVAcDbObjectId@@@Z")]
        private static extern int AcdbGetAdsName(out AdsName name, ObjectId objId);

        [DllImport("accore.dll", CallingConvention = CallingConvention.Cdecl,
            EntryPoint = "acdbEntGet")]
        private static extern IntPtr AcdbEntGet(ref AdsName name);

        private static readonly Dictionary<string, string> DxfToObjectName =
            new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
            {
                ["TCH_WALL"] = "TDbWall",
                ["TCH_COLUMN"] = "TDbColumn",
                ["TCH_OPENING"] = "TDbOpening",
                ["TCH_SLAB"] = "TDbSlab",
                ["TCH_RECTSTAIR"] = "TDbRectStair",
                ["TCH_LINESTAIR"] = "TDbLineStair",
                ["TCH_SLOPEROOF"] = "TDbSlopeRoof",
                ["TCH_KATANA"] = "GlwKatana",
                ["GLW_KATANA"] = "GlwKatana",
                ["LWPOLYLINE"] = "AcDbPolyline",
                ["TEXT"] = "AcDbText",
                ["TCH_SPACE"] = "TDbSpace",
                ["TCH_NORTHTHUMB"] = "TDbSymbNorthThumb",
                ["INSERT"] = "AcDbBlockReference",
                ["MTEXT"] = "AcDbMText",
                ["CIRCLE"] = "AcDbCircle",
                ["ARC"] = "AcDbArc",
                ["POINT"] = "AcDbPoint",
                ["ELLIPSE"] = "AcDbEllipse",
                ["SPLINE"] = "AcDbSpline",
                ["HATCH"] = "AcDbHatch",
                ["TCH_APRON"] = "TDbApron",
                ["TCH_ARROW"] = "TDbSymbArrow",
                ["TCH_AXISLABELSET"] = "TDbAxisLabelSet",
                ["TCH_BALCONY"] = "TDbBalcony",
                ["TCH_CUSPROOF"] = "TDbCuspRoof",
                ["TCH_DIMENSION2"] = "TDbDimension2",
                ["TCH_DRAWINGINDEX"] = "TDbSymbDrawingIndex",
                ["TCH_ELEVATION"] = "TDbSymbElevation",
                ["TCH_FIREZONE"] = "TDbFireZone",
                ["TCH_INDEXPOINTER"] = "TDbSymbIndexPointer",
                ["TCH_MULTILEADER"] = "TDbSymbMultiLeader",
                ["TCH_RADIUSDIM"] = "TDbRadiusDim",
                ["TCH_RUPTURE"] = "TDbSymbRupture",
                ["TCH_SECTIONPATHSIGN"] = "TDbSectionPathSign",
                ["TCH_STEP"] = "TDbStep",
                ["TCH_SYMB_SECTION"] = "TDbSymbSection",
                ["TCH_VERTSLAB"] = "TDbVertSlab",
                ["LINE"] = "AcDbLine"
            };

        private static readonly string[] InProcComProps =
        {
            "Layer", "Color", "TextHeight", "Label", "Elevation", "Thickness",
            "SlopeAngle", "ConstantWidth", "TextString", "Rotation", "Name", "Radius", "Text", "Closed",
            "Area", "MajorRadius", "MinorRadius", "RadiusRatio", "StartAngle", "EndAngle",
            "Measurement", "AttachmentPoint", "Length", "NumberOfFitPoints",
            "LeftWidth", "RightWidth", "Width", "Height", "WinSill",
            "GetKind", "GetSubKind", "StairHeight", "StepNum", "StepWidth",
            "StairWidth", "StairWidth2", "StepTotalNum", "StepNum1", "StepNum2",
            "StepHeight", "Deep", "SectionShapeText", "HoleArea"
        };

        internal static JObject Describe(Entity entity, Transaction tr, bool includeDxf = false)
        {
            string dxfType = "";
            try { dxfType = entity.GetRXClass().DxfName ?? ""; } catch { }
            string objectName = DxfToObjectName.TryGetValue(dxfType, out var mapped)
                ? mapped
                : (string.IsNullOrEmpty(dxfType) ? entity.GetType().Name : dxfType);

            var data = new JObject
            {
                ["handle"] = entity.Handle.ToString().ToUpperInvariant(),
                ["object_name"] = objectName,
                ["dxf_type"] = dxfType,
                ["class_name"] = entity.GetType().Name,
                ["object_id"] = entity.ObjectId.OldIdPtr.ToInt64(),
                ["Layer"] = entity.Layer,
                ["Color"] = entity.ColorIndex,
                ["layer"] = entity.Layer
            };

            try
            {
                var ext = entity.GeometricExtents;
                data["bounds"] = new JArray(
                    new JArray(ext.MinPoint.X, ext.MinPoint.Y, ext.MinPoint.Z),
                    new JArray(ext.MaxPoint.X, ext.MaxPoint.Y, ext.MaxPoint.Z));
            }
            catch (System.Exception ex)
            {
                data["bounds_error"] = ex.Message;
            }

            if (entity is Curve curve && (dxfType == "TCH_WALL" || dxfType == "TCH_DIMENSION2"))
            {
                try
                {
                    data["axisStart"] = ConvertTypedValue(curve.StartPoint);
                    data["axisEnd"] = ConvertTypedValue(curve.EndPoint);
                    data["axisLength"] = curve.GetDistanceAtParameter(curve.EndParam)
                        - curve.GetDistanceAtParameter(curve.StartParam);
                }
                catch (System.Exception) { /* Missing geometry is rejected by curve_axes. */ }
            }
            if (entity is Hatch hatch)
            {
                data["PatternName"] = hatch.PatternName;
                data["PatternScale"] = hatch.PatternScale;
                data["PatternAngle"] = hatch.PatternAngle;
                data["AssociativeHatch"] = hatch.Associative;
                data["NumberOfLoops"] = hatch.NumberOfLoops;
                try { data["Area"] = hatch.Area; } catch (System.Exception) { }
            }
            if (entity is Dimension dim)
            {
                data["object_name"] = dim is Point3AngularDimension ? "AcDb3PointAngularDimension" :
                    "AcDb" + dim.GetType().Name;
            }
            if (entity is BlockReference br)
            {
                data["InsertionPoint"] = ConvertTypedValue(br.Position);
                data["scales"] = new JArray(br.ScaleFactors.X, br.ScaleFactors.Y, br.ScaleFactors.Z);
                data["Rotation"] = br.Rotation;
                data["Name"] = br.Name;
            }
            if (entity is DBText text) data["InsertionPoint"] = ConvertTypedValue(text.Position);
            if (entity is MText mt) data["InsertionPoint"] = ConvertTypedValue(mt.Location);
            if (entity is DBPoint pt) data["Coordinates"] = ConvertTypedValue(pt.Position);
            if (entity is Line line)
            {
                data["StartPoint"] = ConvertTypedValue(line.StartPoint);
                data["EndPoint"] = ConvertTypedValue(line.EndPoint);
            }
            if (entity is Circle circle) data["Center"] = ConvertTypedValue(circle.Center);
            if (entity is Arc arc) data["Center"] = ConvertTypedValue(arc.Center);
            if (entity is Ellipse ellipse) data["Center"] = ConvertTypedValue(ellipse.Center);
            if (entity is Polyline poly)
            {
                var coords = new JArray();
                for (int i = 0; i < poly.NumberOfVertices; i++)
                {
                    var xy = poly.GetPoint2dAt(i);
                    coords.Add(xy.X);
                    coords.Add(xy.Y);
                }
                data["Coordinates"] = coords;
            }
            if (entity is DBText txt)
                data["TextString"] = txt.TextString;
            else if (entity is Polyline pl)
                data["Closed"] = pl.Closed;

            // Optional in-process IDispatch properties (best-effort; never fatal if AutoCAD COM is impaired)
            TryReadInProcProperties(entity, data);

            if (includeDxf)
            {
                var dxf = ReadDxf(entity.ObjectId, tr);
                if (dxf != null)
                {
                    data["dxf"] = dxf;
                    // Backfill standard fields from DXF when in-process IDispatch is unavailable
                    if (dxf["width"] != null && data["Width"] == null) data["Width"] = dxf["width"];
                    if (dxf["height"] != null && data["Height"] == null) data["Height"] = dxf["height"];
                }
            }

            return data;
        }

        private static void TryReadInProcProperties(Entity entity, JObject data)
        {
            object comObj;
            try { comObj = entity.AcadObject; }
            catch { return; }
            if (comObj == null) return;

            var t = comObj.GetType();
            if ((string)data["dxf_type"] == "TCH_OPENING")
            {
                try
                {
                    if ((string)t.InvokeMember("ObjectName", System.Reflection.BindingFlags.GetProperty,
                        null, comObj, null) == "TDbGroupOpening") data["object_name"] = "TDbGroupOpening";
                }
                catch (System.Exception) { /* Retain DXF mapping. */ }
            }
            foreach (var prop in InProcComProps)
            {
                try
                {
                    var val = t.InvokeMember(prop, System.Reflection.BindingFlags.GetProperty, null, comObj, null);
                    if (val is bool flag) data[prop] = flag;
                    else if (val is short small) data[prop] = (int)small;
                    else if (val is int i) data[prop] = i;
                    else if (val is long l) data[prop] = l;
                    else if (val is double d && !double.IsNaN(d) && !double.IsInfinity(d)) data[prop] = d;
                    else if (val is float f && !float.IsNaN(f) && !float.IsInfinity(f)) data[prop] = (double)f;
                    else if (val is string s) data[prop] = s;
                }
                catch { /* Property absent or COM unavailable; DXF path still covers geometry. */ }
            }
        }

        internal static JObject ReadDxf(ObjectId objId, Transaction tr)
        {
            if (objId.IsNull || objId.IsErased) return null;
            if (AcdbGetAdsName(out var ads, objId) != 0) return null;
            IntPtr rbPtr = AcdbEntGet(ref ads);
            if (rbPtr == IntPtr.Zero) return null;

            var pairs = new JArray();
            var points10 = new JArray();
            var points11 = new JArray();
            var hosts330 = new JArray();
            string type0 = null, handle5 = null, layer8 = null;
            double? code40 = null, code41 = null, code50 = null, code149 = null;
            int? f70 = null, f71 = null, f72 = null;
            string hostWallHandle = null;

            using (var rb = DisposableWrapper.Create(typeof(ResultBuffer), rbPtr, true) as ResultBuffer)
            {
                if (rb == null) return null;
                foreach (TypedValue tv in rb)
                {
                    int code = tv.TypeCode;
                    JToken valToken = ConvertTypedValue(tv.Value);
                    pairs.Add(new JArray(code, valToken));

                    if (code == 0 && type0 == null) type0 = Convert.ToString(tv.Value);
                    else if (code == 5 && handle5 == null) handle5 = Convert.ToString(tv.Value)?.ToUpperInvariant();
                    else if (code == 8 && layer8 == null) layer8 = Convert.ToString(tv.Value);
                    else if (code == 10 && TryPoint(tv.Value, out var p10)) points10.Add(p10);
                    else if (code == 11 && TryPoint(tv.Value, out var p11)) points11.Add(p11);
                    else if (code == 40 && code40 == null && TryDouble(tv.Value, out var d40)) code40 = d40;
                    else if (code == 41 && code41 == null && TryDouble(tv.Value, out var d41)) code41 = d41;
                    else if (code == 50 && code50 == null && TryDouble(tv.Value, out var d50)) code50 = d50;
                    else if (code == 149 && code149 == null && TryDouble(tv.Value, out var d149)) code149 = d149;
                    else if (code == 70 && f70 == null && TryInt(tv.Value, out var i70)) f70 = i70;
                    else if (code == 71 && f71 == null && TryInt(tv.Value, out var i71)) f71 = i71;
                    else if (code == 72 && f72 == null && TryInt(tv.Value, out var i72)) f72 = i72;
                    else if (code == 330 && tv.Value is ObjectId refId && !refId.IsNull)
                    {
                        string refHandle = null;
                        string refType = "UNRESOLVED";
                        try
                        {
                            var refObj = tr.GetObject(refId, OpenMode.ForRead);
                            refHandle = refObj.Handle.ToString().ToUpperInvariant();
                            refType = refObj.GetRXClass().DxfName ?? refObj.GetType().Name;
                            if (string.Equals(refType, "TCH_WALL", StringComparison.OrdinalIgnoreCase))
                                hostWallHandle = refHandle;
                        }
                        catch { }
                        hosts330.Add(new JObject { ["handle"] = refHandle, ["type"] = refType });
                    }
                }
            }

            return new JObject
            {
                ["type"] = type0,
                ["handle"] = handle5,
                ["layer"] = layer8,
                ["vertices"] = points10,
                ["insertion_10"] = points10.Count > 0 ? points10[0] : null,
                ["insertion_11"] = points11.Count > 0 ? points11[0] : null,
                ["width"] = code40,
                ["height"] = code41 ?? code149,
                ["height_149"] = code149,
                ["rotation"] = code50,
                ["flags"] = new JArray(f70, f71, f72),
                ["hosts_330"] = hosts330,
                ["host"] = hostWallHandle,
                ["pairs_count"] = pairs.Count,
                ["pairs"] = pairs
            };
        }

        private static bool TryPoint(object v, out JArray arr)
        {
            if (v is Point3d p3) { arr = new JArray(p3.X, p3.Y, p3.Z); return true; }
            if (v is Point2d p2) { arr = new JArray(p2.X, p2.Y); return true; }
            arr = null;
            return false;
        }

        private static bool TryDouble(object v, out double d)
        {
            if (v is double dv) { d = dv; return true; }
            if (v is float fv) { d = fv; return true; }
            if (v is int iv) { d = iv; return true; }
            if (v is short sv) { d = sv; return true; }
            d = 0;
            return false;
        }

        private static bool TryInt(object v, out int i)
        {
            if (v is int iv) { i = iv; return true; }
            if (v is short sv) { i = sv; return true; }
            if (v is long lv) { i = (int)lv; return true; }
            i = 0;
            return false;
        }

        private static JToken ConvertTypedValue(object v)
        {
            if (v == null) return JValue.CreateNull();
            if (v is Point3d p3) return new JArray(p3.X, p3.Y, p3.Z);
            if (v is Point2d p2) return new JArray(p2.X, p2.Y);
            if (v is ObjectId oid) return oid.Handle.ToString().ToUpperInvariant();
            if (v is byte[] bytes) return Convert.ToBase64String(bytes);
            if (v is double d) return double.IsNaN(d) || double.IsInfinity(d) ? JValue.CreateNull() : new JValue(d);
            if (v is float f) return float.IsNaN(f) || float.IsInfinity(f) ? JValue.CreateNull() : new JValue((double)f);
            if (v is short s) return new JValue((int)s);
            if (v is int i) return new JValue(i);
            if (v is long l) return new JValue(l);
            if (v is bool b) return new JValue(b);
            return new JValue(Convert.ToString(v));
        }
    }
}
