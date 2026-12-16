import { useEffect, useRef, type ReactNode } from 'react'
import { X } from 'lucide-react'

export default function Modal({title,children,close,drawer=false}:{
  title:string, children:ReactNode, close:()=>void, drawer?:boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(()=>{
    const dialog = ref.current!
    if (dialog.showModal) dialog.showModal()
    else dialog.open = true
    return ()=>dialog.close?.()
  },[])
  return <dialog ref={ref} className={drawer?'tr-drawer':'tr-modal'} aria-label={title}
    onCancel={close} onClick={e=>{if(e.target===e.currentTarget) close()}}>
    <div className="modal-content stack">
      <div className="row spread"><h2>{title}</h2><button className="icon" onClick={close} aria-label="关闭"><X/></button></div>
      {children}
    </div>
  </dialog>
}
