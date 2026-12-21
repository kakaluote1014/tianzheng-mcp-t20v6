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
        private static JObject HatchAction(Database db, Transaction tr, BlockTableRecord model, JObject p, string action)
        {
            bool create = action == "create";
            if (!create && action != "edit") throw Invalid("hatch action");
            string raw = RequiredString(p, create ? "boundary_handle" : "handle");
            if (!long.TryParse(raw, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var key) || key <= 0 ||
                !db.TryGetObjectId(new Handle(key), out var id) || id.IsErased ||
                !(tr.GetObject(id, OpenMode.ForRead) is Entity source) || source.OwnerId != model.ObjectId)
                throw Invalid("ModelSpace handle");
            Hatch hatch;
            if (create)
            {
                if (!(source is Polyline pl) || !pl.Closed || !(pl.Area > 0.001)) throw Invalid("closed boundary");
                hatch = new Hatch();
                hatch.SetDatabaseDefaults(db);
                Append(tr, model, hatch);
                hatch.Normal = pl.Normal;
                hatch.Elevation = pl.Elevation;
            }
            else
            {
                hatch = source as Hatch ?? throw Invalid("hatch required");
                if (p["pattern_name"] == null && p["pattern_scale"] == null && p["pattern_angle_deg"] == null)
                    throw Invalid("no changes");
                hatch.UpgradeOpen();
            }
            string name = (string)p["pattern_name"] ?? (create ? "SOLID" : hatch.PatternName);
            if (!new[] { "SOLID", "ANSI31", "ANSI37", "NET", "AR-CONC" }.Contains(name))
                throw Invalid("pattern_name");
            hatch.SetHatchPattern(HatchPatternType.PreDefined, name);
            if (name != "SOLID")
            {
                if (p["pattern_scale"] != null)
                {
                    double scale = Number(p["pattern_scale"]);
                    if (scale <= 0) throw Invalid("pattern_scale");
                    hatch.PatternScale = scale;
                }
                if (p["pattern_angle_deg"] != null) hatch.PatternAngle = Rad(p["pattern_angle_deg"]);
                hatch.SetHatchPattern(HatchPatternType.PreDefined, name);
            }
            else if (p["pattern_scale"] != null || p["pattern_angle_deg"] != null) throw Invalid("SOLID");
            if (create)
            {
                hatch.Associative = true;
                hatch.AppendLoop(HatchLoopTypes.Outermost, new ObjectIdCollection(new[] { id }));
            }
            hatch.EvaluateHatch(true);
            if (hatch.NumberOfLoops < 1 || hatch.PatternName != name || (create && !hatch.Associative))
                throw Invalid("hatch readback");
            return Result(tr, hatch);
        }
    }
}
