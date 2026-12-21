import { add } from "@/lib/math"

type Props = { label: string; onClick?: () => void }

/** A button that shows its label. */
export const Button = ({ label, onClick }: Props) => {
  return (
    <button onClick={onClick}>
      it's {label} — {add(1, 2)} </button>
  )
}

/** The page. */
export default function Page() {
  return <div className="page"><Button label="go" /></div>
}
