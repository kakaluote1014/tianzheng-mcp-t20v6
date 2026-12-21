using System;
using System.Collections.Concurrent;
using System.Threading;
using System.Threading.Tasks;
using Autodesk.AutoCAD.ApplicationServices;
using AcApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

namespace TzBridge
{
    public sealed class MainThreadQueue
    {
        private readonly ConcurrentQueue<WorkItem> pending = new ConcurrentQueue<WorkItem>();
        private readonly object gate = new object();
        private volatile bool ready;
        public bool Ready => ready;

        public void Start()
        {
            lock (gate)
            {
                if (ready) return;
                AcApp.Idle += OnIdle;
                ready = true;
            }
        }

        public void Stop()
        {
            lock (gate)
            {
                ready = false;
                AcApp.Idle -= OnIdle;
                while (pending.TryDequeue(out var item))
                {
                    Interlocked.CompareExchange(ref item.State, 2, 0);
                    item.Result.TrySetException(new BridgeFault("SERVICE_STOPPED", "TzBridge stopped."));
                }
            }
        }

        public object InvokeApp(Func<object> action, int timeoutMs = 30000)
        {
            return Enqueue(new WorkItem(action, lockDoc: false), timeoutMs);
        }

        public object InvokeDoc(Func<Document, object> action, int timeoutMs = 30000)
        {
            return Enqueue(new WorkItem(null, lockDoc: true, docAction: action), timeoutMs);
        }

        private object Enqueue(WorkItem item, int timeoutMs)
        {
            lock (gate)
            {
                if (!ready) throw new BridgeFault("SERVICE_STOPPED", "Main-thread queue is stopped.");
                if (pending.Count >= 32) throw new BridgeFault("BUSY", "Too many pending bridge calls.");
                pending.Enqueue(item);
            }
            if (Task.WhenAny(item.Result.Task, Task.Delay(timeoutMs)).GetAwaiter().GetResult() != item.Result.Task)
            {
                Interlocked.CompareExchange(ref item.State, 2, 0);
                throw new BridgeFault("CAD_BUSY_TIMEOUT", "AutoCAD did not reach Idle within timeout.");
            }
            return item.Result.Task.GetAwaiter().GetResult();
        }

        private void OnIdle(object sender, EventArgs args)
        {
            int processed = 0;
            while (ready && processed++ < 4 && pending.TryDequeue(out var item))
            {
                if (Interlocked.CompareExchange(ref item.State, 1, 0) != 0) continue;
                try
                {
                    if (item.LockDoc)
                    {
                        var doc = AcApp.DocumentManager.MdiActiveDocument;
                        if (doc == null) throw new BridgeFault("NO_DOCUMENT", "No active AutoCAD drawing.");
                        using (doc.LockDocument())
                            item.Result.TrySetResult(item.DocAction(doc));
                    }
                    else
                    {
                        item.Result.TrySetResult(item.AppAction());
                    }
                }
                catch (System.Exception ex)
                {
                    item.Result.TrySetException(ex);
                }
                finally
                {
                    Interlocked.Exchange(ref item.State, 3);
                }
            }
        }

        private sealed class WorkItem
        {
            internal int State;
            internal readonly bool LockDoc;
            internal readonly Func<object> AppAction;
            internal readonly Func<Document, object> DocAction;
            internal readonly TaskCompletionSource<object> Result =
                new TaskCompletionSource<object>(TaskCreationOptions.RunContinuationsAsynchronously);

            internal WorkItem(Func<object> appAction, bool lockDoc, Func<Document, object> docAction = null)
            {
                AppAction = appAction;
                LockDoc = lockDoc;
                DocAction = docAction;
            }
        }
    }
}
