import { createFileRoute } from '@tanstack/react-router'
import { DigitalTwinWorkspace } from '../features/twin/workspace/DigitalTwinWorkspace'

export const Route = createFileRoute('/twin')({
  component: TwinPage,
})

function TwinPage() {
  return <DigitalTwinWorkspace />
}
