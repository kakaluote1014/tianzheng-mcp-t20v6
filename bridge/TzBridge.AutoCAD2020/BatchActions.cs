using System;
using System.Linq;
using System.Globalization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Colors;
using Newtonsoft.Json.Linq;

namespace TzBridge
{
    internal static partial class CadActions
    {
        private static BridgeFault Invalid(string key) => new BridgeFault("INVALID_PARAMS", key);

        private static double Number(JToken v)
        {
            if (v == null || (v.Type != JTokenType.Float && v.Type != JTokenType.Integer)
                || double.IsNaN((double)v) || double.IsInfinity((double)v)) throw Invalid("finite number required");
            return (double)v;
        }

        private static object ConvertProperty(object current, JToken value)
        {
            if (current == null || current == DBNull.Value)
            {
                if (value.Type == JTokenType.String) return (string)value;
                if (value.Type == JTokenType.Boolean) return (bool)value;
                if (value.Type == JTokenType.Integer || value.Type == JTokenType.Float) return Number(value);
                throw Invalid("Incompatible property type");
            }
            if (current is string && value.Type == JTokenType.String) return (string)value;
            if (current is bool && value.Type == JTokenType.Boolean) return (bool)value;
            if (current is double) return Number(value);
            if (current is float && Math.Abs(Number(value)) <= float.MaxValue) return (float)Number(value);
            if (current is decimal) return (decimal)Number(value);
            if ((current is int || current is short || current is long || current is byte
                    || current is uint || current is ushort || current is ulong)
                && Number(value) == Math.Truncate(Number(value)))
                return Convert.ChangeType(Number(value), current.GetType(), CultureInfo.InvariantCulture);
            throw Invalid("Incompatible property type");
        }

        private static Point3d Pt(JToken v)
        {
            if (!(v is JArray a) || a.Count < 2 || a.Count > 3) throw Invalid("point");
            return new Point3d(Number(a[0]), Number(a[1]), a.Count == 3 ? Number(a[2]) : 0);
        }

        private static double Rad(JToken v) => v == null ? 0 : Number(v) * Math.PI / 180;

        private static Entity Geometry(string kind, JObject p)
        {
            Point3d P(string key) => Pt(p[key]);
            switch (kind)
            {
                case "point": return new DBPoint(P("point"));
                case "line": return new Line(P("start"), P("end"));
                case "circle": return new Circle(P("center"), Vector3d.ZAxis, Number(p["radius"]));
                case "arc": return new Arc(P("center"), Number(p["radius"]), Rad(p["start_angle_deg"]), Rad(p["end_angle_deg"]));
                case "ellipse": return new Ellipse(P("center"), Vector3d.ZAxis, P("major_axis").GetAsVector(),
                    Number(p["radius_ratio"]), 0, 2 * Math.PI);
                case "spline":
                    var fit = new Point3dCollection(p["points"].Select(Pt).ToArray());
                    var start = P("start_tangent").GetAsVector();
                    var end = P("end_tangent").GetAsVector();
                    return start.IsZeroLength() && end.IsZeroLength()
                        ? new Spline(fit, 3, 1e-8)
                        : new Spline(fit, start, end, 3, 1e-8);
                case "text": return new DBText { Position = P("point"), Height = Number(p["height"]), TextString = RequiredString(p, "text") };
                case "polyline":
                    var line = new Polyline();
                    foreach (var pt in p["points"].Select(Pt))
                        line.AddVertexAt(line.NumberOfVertices, new Point2d(pt.X, pt.Y), 0, 0, 0);
                    line.Closed = (bool?)p["closed"] ?? false;
                    line.Elevation = Number(p["elevation"] ?? 0);
                    line.ConstantWidth = Number(p["constant_width"] ?? 0);
                    return line;
                default: throw Invalid(kind);
            }
        }

        private static Dimension NewDimension(Database db, JObject p)
        {
            Point3d P(string key) => Pt(p[key]);
            var style = db.Dimstyle;
            var length = Number(p["leader_length"] ?? 0);
            Dimension dim;
            switch (RequiredString(p, "kind"))
            {
                case "aligned": dim = new AlignedDimension(P("ext1"), P("ext2"), P("text_position"), "", style); break;
                case "linear": dim = new RotatedDimension(Rad(p["rotation_deg"]), P("ext1"), P("ext2"), P("dim_line_point"), "", style); break;
                case "radial": dim = new RadialDimension(P("center"), P("chord_point"), length, "", style); break;
                case "diameter": dim = new DiametricDimension(P("chord_point"), P("far_chord_point"), length, "", style); break;
                case "angular": dim = new Point3AngularDimension(P("vertex"), P("first_endpoint"), P("second_endpoint"), P("text_position"), "", style); break;
                default: throw Invalid("dimension kind");
            }
            if (p["text_height"] != null) dim.Dimtxt = Number(p["text_height"]);
            return dim;
        }

        private static void Append(Transaction tr, BlockTableRecord owner, Entity entity)
        {
            if (!owner.IsWriteEnabled) owner.UpgradeOpen();
            owner.AppendEntity(entity);
            tr.AddNewlyCreatedDBObject(entity, true);
        }

        private static JObject Result(Transaction tr, Entity e) => new JObject
        {
            ["handle"] = e.Handle.ToString(), ["entity"] = DxfReader.Describe(e, tr)
        };

        private static void PurgeUnused(Database db, DBObject obj)
        {
            var ids = new ObjectIdCollection { obj.ObjectId };
            db.Purge(ids);
            if (ids.Count != 1) throw Invalid("Definition is in use");
            obj.Erase();
        }

        private static JObject LayerAction(Database db, Transaction tr, JObject p, string action)
        {
            bool Usable(ObjectId id) => !id.IsNull && id.IsValid && !id.IsErased;
            ObjectId RequireId(ObjectId id, string field)
            {
                if (!Usable(id)) throw new BridgeFault("NATIVE_ERROR", "Invalid layer reference: " + field);
                return id;
            }

            // Never open a null linetype or report a guessed name for an existing layer.
            string LinetypeName(ObjectId id) => Usable(id)
                ? ((LinetypeTableRecord)tr.GetObject(id, OpenMode.ForRead)).Name
                : string.Empty;

            var table = (LayerTable)tr.GetObject(RequireId(db.LayerTableId, "LayerTableId"), OpenMode.ForRead);
            var current = RequireId(db.Clayer, "Clayer");
            JObject Info(LayerTableRecord r) => new JObject
            {
                ["handle"] = r.Handle.ToString(), ["name"] = r.Name, ["color"] = Math.Abs((int)r.Color.ColorIndex), ["layer_on"] = !r.IsOff,
                ["linetype"] = LinetypeName(r.LinetypeObjectId),
                ["lock"] = r.IsLocked, ["freeze"] = r.IsFrozen, ["active"] = r.ObjectId == db.Clayer
            };
            if (action == "list")
            {
                var rows = new JArray();
                foreach (ObjectId id in table)
                {
                    if (!Usable(id)) continue;
                    var row = (LayerTableRecord)tr.GetObject(id, OpenMode.ForRead);
                    if (row.Name.StartsWith((string)p["prefix"] ?? "", StringComparison.OrdinalIgnoreCase)) rows.Add(Info(row));
                }
                return new JObject { ["layers"] = rows, ["active_layer"] = ((LayerTableRecord)tr.GetObject(current, OpenMode.ForRead)).Name };
            }
            string name = RequiredString(p, "name");
            LayerTableRecord layer;
            if (action == "create")
            {
                if (table.Has(name)) throw Invalid("duplicate layer");
                var continuous = RequireId(db.ContinuousLinetype, "ContinuousLinetype");
                table.UpgradeOpen();
                layer = new LayerTableRecord { Name = name, LinetypeObjectId = continuous };
                RequireId(table.Add(layer), name);
                tr.AddNewlyCreatedDBObject(layer, true);
            }
            else
            {
                if (!table.Has(name)) throw Invalid("unknown layer");
                layer = (LayerTableRecord)tr.GetObject(RequireId(table[name], name), OpenMode.ForWrite);
                if (layer.IsDependent) throw Invalid("xref layer");
            }
            var layerId = RequireId(layer.ObjectId, name);
            switch (action)
            {
                case "create":
                case "edit":
                    if (((bool?)p["freeze"] == true || (bool?)p["layer_on"] == false)
                        && (layerId == current || name == "0" || name.Equals("Defpoints", StringComparison.OrdinalIgnoreCase)))
                        throw Invalid("Cannot hide protected or current layer");
                    if (p["color"] != null) layer.Color = Color.FromColorIndex(ColorMethod.ByAci, (short)p["color"]);
                    if (p["layer_on"] != null) layer.IsOff = !(bool)p["layer_on"];
                    if (p["freeze"] != null) layer.IsFrozen = (bool)p["freeze"];
                    if (p["lock"] != null) layer.IsLocked = (bool)p["lock"];
                    break;
                case "set_active": if (layer.IsFrozen) throw Invalid(name); db.Clayer = layerId; break;
                case "rename":
                case "delete":
                    if (current == layerId || name == "0" || name.Equals("Defpoints", StringComparison.OrdinalIgnoreCase)) throw Invalid(name);
                    if (action == "rename") layer.Name = RequiredString(p, "new_name");
                    else
                    {
                        PurgeUnused(db, layer);
                        return new JObject { ["deleted"] = name };
                    }
                    break;
                default: throw Invalid(action);
            }
            return new JObject { ["layer"] = Info(layer) };
        }

        private static JObject BlockAction(Database db, Transaction tr, BlockTable table, BlockTableRecord model, JObject p, string action)
        {
            if (action == "list")
            {
                var rows = new JArray();
                foreach (ObjectId id in table)
                {
                    var r = (BlockTableRecord)tr.GetObject(id, OpenMode.ForRead);
                    if (!((bool?)p["include_system"] ?? false) && (r.IsLayout || r.IsAnonymous || r.Name.StartsWith("*"))) continue;
                    if (r.Name.StartsWith((string)p["prefix"] ?? "", StringComparison.OrdinalIgnoreCase))
                        rows.Add(new JObject { ["name"] = r.Name, ["is_layout"] = r.IsLayout, ["is_xref"] = r.IsFromExternalReference,
                            ["base_point"] = new JArray(r.Origin.X, r.Origin.Y, r.Origin.Z), ["item_count"] = r.Cast<ObjectId>().Count() });
                }
                return new JObject { ["blocks"] = rows };
            }
            string name = RequiredString(p, "name");
            if (name.StartsWith("*")) throw Invalid(name);
            if (action == "define")
            {
                if (table.Has(name) || !(p["items"] is JArray items) || items.Count == 0) throw Invalid(name);
                var block = new BlockTableRecord { Name = name, Origin = Pt(p["base_point"] ?? new JArray(0, 0)) };
                table.UpgradeOpen();
                table.Add(block);
                tr.AddNewlyCreatedDBObject(block, true);
                foreach (JObject item in items)
                {
                    var e = Geometry(RequiredString(item, "kind"), item);
                    e.LayerId = db.LayerZero;
                    Append(tr, block, e);
                }
                return new JObject { ["name"] = block.Name, ["count"] = block.Cast<ObjectId>().Count() };
            }
            if (!table.Has(name)) throw Invalid(name);
            var def = (BlockTableRecord)tr.GetObject(table[name], OpenMode.ForRead);
            if (def.IsLayout || def.IsAnonymous || def.IsFromExternalReference || def.IsDependent) throw Invalid(name);
            if (action == "insert")
            {
                var reference = new BlockReference(Pt(p["point"]), def.ObjectId)
                {
                    Rotation = Rad(p["rotation_deg"]),
                    ScaleFactors = new Scale3d(Number(p["scale_x"] ?? 1), Number(p["scale_y"] ?? 1), Number(p["scale_z"] ?? 1))
                };
                Append(tr, model, reference);
                return Result(tr, reference);
            }
            if (action != "delete") throw Invalid(action);
            def.UpgradeOpen();
            PurgeUnused(db, def);
            return new JObject { ["deleted"] = name };
        }

        private static JObject EntityAction(Database db, Transaction tr, BlockTableRecord model, JObject p, string action, bool block)
        {
            if (p["erase_source"] != null && p["erase_source"].Type != JTokenType.Boolean)
                throw Invalid("erase_source must be boolean");
            var raw = RequiredString(p, "handle");
            if (!long.TryParse(raw, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var h) || h <= 0 ||
                !db.TryGetObjectId(new Handle(h), out var id) || id.IsErased ||
                !(tr.GetObject(id, OpenMode.ForRead) is Entity source) || source.OwnerId != model.ObjectId)
                throw Invalid("ModelSpace handle");
            if (block)
            {
                if (!(source is BlockReference br) || br.IsDynamicBlock || br.AttributeCollection.Count != 0)
                    throw Invalid("simple block reference required");
                var def = (BlockTableRecord)tr.GetObject(br.BlockTableRecord, OpenMode.ForRead);
                if (def.IsFromExternalReference || def.IsAnonymous || !def.Explodable) throw Invalid("unsupported block");
                var scale = br.ScaleFactors;
                if (Math.Abs(scale.X) < 1e-9 || Math.Abs(scale.X - scale.Y) > 1e-9 || Math.Abs(scale.X - scale.Z) > 1e-9)
                    throw Invalid("uniform nonzero scale required");
                var objects = new DBObjectCollection();
                br.Explode(objects);
                if (objects.Count == 0 || objects.Count != def.Cast<ObjectId>().Count()) throw Invalid("incomplete explosion");
                var handles = new JArray();
                foreach (Entity e in objects)
                {
                    Append(tr, model, e);
                    handles.Add(e.Handle.ToString());
                }
                if ((bool?)p["erase_source"] ?? true) { source.UpgradeOpen(); source.Erase(); }
                return new JObject { ["handles"] = handles };
            }
            if (action == "erase")
            {
                source.UpgradeOpen();
                source.Erase();
                return new JObject { ["deleted"] = raw };
            }
            if (action == "scale")
            {
                source.UpgradeOpen();
                double factor = Number(p["scale_factor"]);
                if (factor <= 0) throw Invalid("scale_factor");
                source.TransformBy(Matrix3d.Scaling(factor, Pt(p["base_point"])));
                return Result(tr, source);
            }
            Matrix3d transform;
            if (action == "mirror")
            {
                var a = Pt(p["axis_start"]);
                using (var plane = new Plane(a, (Pt(p["axis_end"]) - a).CrossProduct(Vector3d.ZAxis)))
                    transform = Matrix3d.Mirroring(plane);
            }
            else if (action == "copy") transform = Matrix3d.Displacement(Pt(p["delta"]).GetAsVector());
            else throw Invalid(action);
            var copy = (Entity)source.Clone();
            Append(tr, model, copy);
            copy.TransformBy(transform);
            if (action == "mirror" && ((bool?)p["erase_source"] ?? false)) { source.UpgradeOpen(); source.Erase(); }
            return Result(tr, copy);
        }

        internal static JObject Batch(Document doc, string method, JObject p)
        {
            var db = doc.Database;
            using (var tr = db.TransactionManager.StartTransaction())
            {
                var table = (BlockTable)tr.GetObject(db.BlockTableId, OpenMode.ForRead);
                var model = (BlockTableRecord)tr.GetObject(table[BlockTableRecord.ModelSpace], OpenMode.ForRead);
                var action = (string)p["action"];
                JObject result;
                if (method == "layer_action") result = LayerAction(db, tr, p, action);
                else if (method == "hatch_action") result = HatchAction(db, tr, model, p, action);
                else if (method == "block_action" && action != "explode") result = BlockAction(db, tr, table, model, p, action);
                else if (method == "entity_action" || method == "block_action")
                    result = EntityAction(db, tr, model, p, action, method == "block_action");
                else
                {
                    Entity e;
                    if (method == "add_dimension") e = NewDimension(db, p);
                    else if (method == "add_geometry") e = Geometry(RequiredString(p, "kind"), p);
                    else if (method == "add_mtext")
                    {
                        var mt = new MText { Width = Number(p["width"]), Contents = RequiredString(p, "text") };
                        if (p["height"] != null) mt.TextHeight = Number(p["height"]);
                        if (p["attachment"] != null) mt.Attachment = (AttachmentPoint)(int)p["attachment"];
                        mt.Rotation = Rad(p["rotation_deg"]);
                        mt.Location = Pt(p["point"]);
                        e = mt;
                    }
                    else throw Invalid(method);
                    Append(tr, model, e);
                    result = Result(tr, e);
                }
                tr.Commit();
                return result;
            }
        }
    }
}
