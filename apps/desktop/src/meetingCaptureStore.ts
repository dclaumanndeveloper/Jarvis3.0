export type CaptureSegment = { key: string; project: string; audio: ArrayBuffer | null; text: string | null };
function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("jarvis-meeting-capture", 2);
    request.onupgradeneeded = () => {
      const store = request.result.objectStoreNames.contains("segments") ? request.transaction!.objectStore("segments") : request.result.createObjectStore("segments", { keyPath: "key" });
      if (!store.indexNames.contains("project")) store.createIndex("project", "project");
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
export async function storeSegment(segment: CaptureSegment) {
  const db = await database();
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction("segments", "readwrite");
      transaction.objectStore("segments").put(segment);
      transaction.oncomplete = () => resolve(); transaction.onerror = () => reject(transaction.error); transaction.onabort = () => reject(transaction.error);
    });
  } finally { db.close(); }
}
export async function captureSegments(project: string): Promise<CaptureSegment[]> {
  const db = await database();
  try {
    return await new Promise((resolve, reject) => {
      const request = db.transaction("segments").objectStore("segments").index("project").getAll(project);
      request.onsuccess = () => resolve((request.result as CaptureSegment[]).filter(item => item.project === project).sort((a, b) => a.key.localeCompare(b.key)));
      request.onerror = () => reject(request.error);
    });
  } finally { db.close(); }
}
export async function discardCapture(project: string) {
  const segments = await captureSegments(project), db = await database();
  try {
    await new Promise<void>((resolve, reject) => {
      const transaction = db.transaction("segments", "readwrite");
      segments.forEach(segment => transaction.objectStore("segments").delete(segment.key));
      transaction.oncomplete = () => resolve(); transaction.onerror = () => reject(transaction.error); transaction.onabort = () => reject(transaction.error);
    });
  } finally { db.close(); }
}
