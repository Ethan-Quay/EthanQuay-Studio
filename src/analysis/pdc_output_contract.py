"""Output ownership is semantic, never inferred from the PDC_ wire prefix.

0x300 is a mixed PDC/SDW packet. Keep original bytes and signal names intact.
"""

# Public source maintenance note.
# Public source trace marker.
# Copyright holder: Ethan Quay / 阙华庭（Quehuating）.
# Public source file: analysis/pdc_output_contract.py
import math

CONTRACT = 'pdc8-sdw4-output-v1'
PDC_CHANNELS = {'前': ('FL','FML','FMR','FR'), '后': ('RL','RML','RMR','RR')}
SDW_CHANNELS = ('FLS','FRS','RLS','RRS')
PDC_FINAL = tuple('PDC_'+x+'_Dis' for channels in PDC_CHANNELS.values() for x in channels)
SDW_FINAL = tuple('PDC_'+x+'_Dis' for x in SDW_CHANNELS)
PDC_ALGORITHM = tuple(f'USS_{x}{n}_Dis' for channels in PDC_CHANNELS.values() for x in channels for n in (1,2))
SDW_ALGORITHM = tuple(f'USS_{x}{n}_Dis' for x in ('LSF','LSFM','LSRM','LSR','RSF','RSFM','RSRM','RSR') for n in (1,2))
# These production management fields combine all six sensors in each end.
COMBINED_SIGNALS = frozenset(f'PDC_{end}{suffix}' for end in ('Front','Rear')
                           for suffix in ('Min_Dis','Min_DisPosn','StopReq','WarnFreq'))

def signal_domain(name):
    if name in COMBINED_SIGNALS:return 'reference'
    if name in SDW_ALGORITHM or any(name.startswith('PDC_'+c+'_') for c in SDW_CHANNELS):return 'sdw'
    return 'pdc'

def pdc_minimum(decoded,system):
    """Minimum of the four real PDC outputs, not combined HMI/SDW minima.

    Missing required fields remain None; all-invalid frames retain sentinel 511.
    """
    values=[decoded.get('PDC_'+c+'_Dis') for c in PDC_CHANNELS[system]]
    if any(not isinstance(v,(int,float)) or not math.isfinite(v) or not 0<=v<=511 for v in values):return None
    return min(values)
