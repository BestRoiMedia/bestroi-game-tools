import sys,glob,os,cv2,numpy as np
src,dst=sys.argv[1:3]; os.makedirs(dst,exist_ok=True)
for f in sorted(glob.glob(src+"/*.png")):
    a=cv2.imread(f); lab=cv2.cvtColor(a,cv2.COLOR_BGR2LAB).astype(float)
    corners=np.vstack([lab[:20,:20].reshape(-1,3),lab[:20,-20:].reshape(-1,3),lab[-20:,:20].reshape(-1,3),lab[-20:,-20:].reshape(-1,3)])
    d=np.linalg.norm(lab-np.median(corners,0),axis=2)
    m=(d>14).astype(np.uint8)
    n,L,st,_=cv2.connectedComponentsWithStats(m)
    keep=1+int(np.argmax(st[1:,4])) if n>1 else 0
    m=(L==keep).astype(np.uint8)
    al=cv2.GaussianBlur(m.astype(np.float32),(0,0),.6)
    cv2.imwrite(os.path.join(dst,os.path.basename(f)),np.dstack([a,(al*255).astype(np.uint8)]))
