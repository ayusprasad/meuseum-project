import { useState } from 'react';
import { Badge, Banner, Button, Card, ChartCard, Checkbox, DataTable, Dialog, Drawer, EmptyState, Icon, IconButton, Input, ProgressSteps, RoleBadge, Select, Skeleton, StatTile, Tabs, Textarea, Toast, Toggle } from './ui';

export default function DesignGallery() {
  const [tab, setTab] = useState('Visitor');
  const [dialogOpen, setDialogOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [toastOpen, setToastOpen] = useState(false);
  const [enabled, setEnabled] = useState(true);
  return <section className="design-gallery staff-page" aria-labelledby="design-title">
    <p className="eyebrow">MUSEUM GUIDE · DESIGN SYSTEM</p>
    <h1 id="design-title">Interface parts</h1>
    <p>Preview the shared controls in both themes using the theme button in the page header.</p>
    <Banner>Pages load their records from the museum service.</Banner>
    <div className="design-grid">
      <Card><h2>Typography and color</h2><p className="design-display">An object, closer.</p><p>Body copy is sized for comfortable reading.</p><div className="design-swatches"><span>Paper</span><span>Forest</span><span>Terracotta</span><span>Gold</span></div></Card>
      <Card><h2>Actions and status</h2><div className="design-row"><Button>Continue</Button><Button variant="secondary">Cancel</Button><IconButton label="Search"><Icon name="search" /></IconButton></div><div className="design-row"><Badge>Waiting for review</Badge><Badge tone="success">Ready</Badge><Badge tone="warning">Needs attention</Badge><Badge tone="danger">Could not load</Badge><RoleBadge role="MANAGER" /></div></Card>
      <Card><h2>Form fields</h2><Input label="Search the collection" placeholder="Find an artifact" /><Textarea label="Your message" placeholder="Write a message" /><Select label="Time period"><option>Choose a period</option></Select><Checkbox label="Include published records" /><Toggle label="Live updates" checked={enabled} onChange={setEnabled} /></Card>
      <Card><h2>Navigation</h2><Tabs label="Example page sections" items={['Visitor', 'Staff', 'Manager']} value={tab} onChange={setTab} /><p>Current view: {tab}</p><ProgressSteps steps={[{ label: 'Choose document', state: 'done' }, { label: 'Review details', state: 'current' }, { label: 'Publish', state: 'upcoming' }]} /></Card>
      <Card><h2>Loading and empty</h2><Skeleton lines={2} /><EmptyState title="No records yet">No sample records are included in this preview.</EmptyState><Button variant="secondary" onClick={() => setToastOpen(true)}>Show toast</Button>{toastOpen && <Toast message="Preview message. No museum data changed." onDismiss={() => setToastOpen(false)} />}</Card>
      <Card><h2>Summary and overlays</h2><StatTile label="Records in this view" value="—" note="Waiting for live museum records" /><div className="design-row"><Button variant="secondary" onClick={() => setDialogOpen(true)}>Open dialog</Button><Button variant="secondary" onClick={() => setDrawerOpen(true)}>Open drawer</Button></div></Card>
      <Card><h2>Tables and charts</h2><DataTable items={[]} columns={[{ key: 'artifact', label: 'Artifact' }]} label="Live museum records" /><ChartCard title="Live collection activity" items={[]} columns={[{ key: 'label', label: 'Category' }]} labelFor={() => ''} valueFor={() => 0} /></Card>
    </div>
    <Dialog open={dialogOpen} onClose={() => setDialogOpen(false)} label="Example dialog"><h2>Confirm an action</h2><p>Dialog content stays focused until it closes.</p><Button onClick={() => setDialogOpen(false)}>Close</Button></Dialog>
    <Drawer open={drawerOpen} onClose={() => setDrawerOpen(false)} label="Example navigation drawer"><h2>Navigation drawer</h2><p>Overlays use the native dialog focus and Escape behavior.</p><Button onClick={() => setDrawerOpen(false)}>Close drawer</Button></Drawer>
  </section>;
}
