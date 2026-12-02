import * as THREE from 'three'
import type { EquipmentKind } from '../model/types'
import { createEquipmentVisual, type EquipmentVisual } from './createEquipment'

export interface FactoryScene {
  root: THREE.Group
  packageGroup: THREE.Group
  equipment: Map<string, EquipmentVisual>
  labelAnchors: Map<string, THREE.Vector3>
}

interface Placement {
  kind: EquipmentKind
  id: string
  position: [number, number, number]
  labelOffset: number
}

const PLACEMENTS: Placement[] = [
  { kind: 'compressor', id: 'compressor', position: [-1.4, 0, 0], labelOffset: 3.2 },
  { kind: 'motor', id: 'motor', position: [-4.4, 0, 0], labelOffset: 2.2 },
  { kind: 'reservoir', id: 'reservoir', position: [5.2, 0, 0], labelOffset: 4.4 },
  { kind: 'pipeline', id: 'pipeline', position: [0, 0, 0], labelOffset: 2.0 },
  { kind: 'valve', id: 'valve', position: [1.8, 1.35, 0], labelOffset: 1.5 },
  { kind: 'cooler', id: 'cooler', position: [1.2, 0, 2.8], labelOffset: 2.2 },
  { kind: 'control_panel', id: 'panel', position: [-2.4, 0, 2.9], labelOffset: 2.5 },
]

const LOW_DETAIL_SIZE: Record<EquipmentKind, [number, number, number]> = {
  compressor: [4.6, 2.8, 2.5],
  motor: [2.4, 1.8, 1.7],
  reservoir: [2.4, 4.4, 2.4],
  pipeline: [7.4, 1.2, 0.8],
  valve: [0.8, 1.4, 0.8],
  cooler: [2.4, 1.8, 1.3],
  control_panel: [1.6, 2.2, 0.8],
  pump: [2.5, 1.8, 1.5],
}

const LOW_DETAIL_COLOR: Record<EquipmentKind, number> = {
  compressor: 0x4b5b70,
  motor: 0x46566b,
  reservoir: 0x5a6b82,
  pipeline: 0x52637a,
  valve: 0x5f6f85,
  cooler: 0x4d5d73,
  control_panel: 0x223047,
  pump: 0x4b5b70,
}

export function createFactoryScene(): FactoryScene {
  const root = new THREE.Group()
  root.name = 'qorvexa-factory'
  const packageGroup = new THREE.Group()
  packageGroup.name = 'apu-package'
  packageGroup.userData.equipmentId = 'apu-package'
  root.add(packageGroup)

  addEnvironment(root)
  addInstancedFloorBolts(root)

  const equipment = new Map<string, EquipmentVisual>()
  const labelAnchors = new Map<string, THREE.Vector3>()

  for (const placement of PLACEMENTS) {
    const visual = createEquipmentVisual(placement.kind, placement.id)
    const lod = new THREE.LOD()
    lod.name = `lod:${placement.id}`
    lod.position.set(...placement.position)

    visual.group.position.set(0, 0, 0)
    lod.addLevel(visual.group, 0)

    const [width, height, depth] = LOW_DETAIL_SIZE[placement.kind]
    const lowMaterial = new THREE.MeshStandardMaterial({
      color: LOW_DETAIL_COLOR[placement.kind],
      metalness: 0.35,
      roughness: 0.65,
    })
    const lowDetail = new THREE.Mesh(new THREE.BoxGeometry(width, height, depth), lowMaterial)
    lowDetail.position.y = height / 2
    lowDetail.userData.equipmentId = placement.id
    lowDetail.castShadow = false
    lowDetail.receiveShadow = true
    lod.addLevel(lowDetail, 22)

    visual.lod = lod
    visual.lowDetailMaterial = lowMaterial
    visual.basePosition.set(...placement.position)
    packageGroup.add(lod)
    equipment.set(placement.id, visual)
    labelAnchors.set(
      placement.id,
      new THREE.Vector3(
        placement.position[0],
        placement.position[1] + placement.labelOffset,
        placement.position[2],
      ),
    )
  }

  return { root, packageGroup, equipment, labelAnchors }
}

function addEnvironment(root: THREE.Group): void {
  const floorMaterial = new THREE.MeshStandardMaterial({
    color: 0x0a1322,
    metalness: 0.05,
    roughness: 0.95,
  })
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(34, 26), floorMaterial)
  floor.rotation.x = -Math.PI / 2
  floor.position.y = -0.02
  floor.receiveShadow = true
  root.add(floor)

  const grid = new THREE.GridHelper(34, 34, 0x22314a, 0x162136)
  grid.position.y = 0.005
  root.add(grid)

  const wallMaterial = new THREE.MeshStandardMaterial({
    color: 0x0d1728,
    metalness: 0.15,
    roughness: 0.8,
  })
  const backWall = new THREE.Mesh(new THREE.BoxGeometry(34, 5, 0.3), wallMaterial)
  backWall.position.set(0, 2.5, -10)
  backWall.receiveShadow = true
  root.add(backWall)

  const leftWall = new THREE.Mesh(new THREE.BoxGeometry(0.3, 5, 20), wallMaterial)
  leftWall.position.set(-16, 2.5, 0)
  leftWall.receiveShadow = true
  root.add(leftWall)

  const rightWall = leftWall.clone()
  rightWall.position.x = 16
  root.add(rightWall)

  const stripeMaterial = new THREE.MeshBasicMaterial({ color: 0xd6a21a })
  for (const [x, z, width, depth] of [
    [-1.4, 2.0, 12, 0.06],
    [-1.4, -2.0, 12, 0.06],
    [-7.4, 0, 0.06, 4.0],
    [4.6, 0, 0.06, 4.0],
  ] as const) {
    const stripe = new THREE.Mesh(new THREE.PlaneGeometry(width, depth), stripeMaterial)
    stripe.rotation.x = -Math.PI / 2
    stripe.position.set(x, 0.012, z)
    root.add(stripe)
  }

  const rackMaterial = new THREE.MeshStandardMaterial({
    color: 0x2a374d,
    metalness: 0.7,
    roughness: 0.35,
  })
  for (const x of [-12, -6, 0, 6, 12]) {
    const post = new THREE.Mesh(new THREE.BoxGeometry(0.16, 5.2, 0.16), rackMaterial)
    post.position.set(x, 2.6, -8.8)
    post.castShadow = true
    root.add(post)
  }
  for (const y of [1.4, 3.0, 4.6]) {
    const beam = new THREE.Mesh(new THREE.BoxGeometry(26, 0.14, 0.14), rackMaterial)
    beam.position.set(0, y, -8.8)
    root.add(beam)
  }

  const lightMaterial = new THREE.MeshBasicMaterial({ color: 0xbfdbfe })
  for (const x of [-9, -3, 3, 9]) {
    const panel = new THREE.Mesh(new THREE.PlaneGeometry(2.2, 0.16), lightMaterial)
    panel.rotation.x = Math.PI / 2
    panel.position.set(x, 6.0, -2)
    root.add(panel)
  }
}

function addInstancedFloorBolts(root: THREE.Group): void {
  const geometry = new THREE.CylinderGeometry(0.035, 0.035, 0.03, 6)
  const material = new THREE.MeshStandardMaterial({
    color: 0x64748b,
    metalness: 0.8,
    roughness: 0.3,
  })
  const count = 48
  const bolts = new THREE.InstancedMesh(geometry, material, count)
  const dummy = new THREE.Object3D()
  for (let index = 0; index < count; index += 1) {
    const row = Math.floor(index / 12)
    const column = index % 12
    dummy.position.set(-6.6 + column * 1.2, 0.015, -1.8 + row * 1.2)
    dummy.updateMatrix()
    bolts.setMatrixAt(index, dummy.matrix)
  }
  bolts.instanceMatrix.needsUpdate = true
  bolts.name = 'instanced-floor-bolts'
  root.add(bolts)
}
