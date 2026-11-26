# Script created by SANSScript at 14/12/2023 16:36:22

import sys
from genie_python import genie as g, BLOCK_NAMES as b
sys.path.append(r"c:\instrument\scripts")
from instrument.larmor import * # pylint: disable=wildcard-import, unused-wildcard-import

#######
# IMPORTANT COMMANDS
#
# g.waitfor_time(60)
# This waits for a certain number of seconds (in this case 60).
#
# g.cset(Julabo1_SP=10)
# g.cset(Julabo2_SP=10)
# These change the temperature of the Julabos (in this case to 10C), #1 is top and #2 is bottom.
#######

def Labradoodle():
    g.change_sample_par('Width', '6')
    g.change_sample_par('height', '8')
    g.change_sample_par('Geometry', 'Flat Plate')

# 10C
    #g.cset(Julabo1_SP=10)
    #g.cset(Julabo2_SP=10)

# trans top 10C
    #for i in range(1):
        #do_trans(title='{MTcell}',pos='AT', uamps=3, thickness=1)
        
        #do_trans(title='{D2O_10oC}',pos='BT', uamps=3, thickness=2)
        
        #do_trans(title='{octane_10oC}',pos='CT', uamps=3, thickness=1)
        
        #do_trans(title='{d-octane_10oC}',pos='DT', uamps=3, thickness=2)

# sans top 10C
    for i in range(1):
        #do_sans(title='{MTcell}',pos='AT', uamps=14, thickness=1, dae='event')
        
        do_sans(title='{D2O_10oC}',pos='BT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{octane_10oC}',pos='CT', uamps=14, thickness=1, dae='event')
        
        do_sans(title='{d-octane_10oC}',pos='DT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{IS553_pureAOT_10oC}',pos='ET', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS554_C12E5_7_10oC}',pos='FT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS555_C12E5_8_10oC}',pos='GT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS556_C12E5_9_10oC}',pos='HT', uamps=7, thickness=1, dae='event')

        do_trans(title='{IS553_pureAOT_10oC}',pos='ET', uamps=3, thickness=1)
        
        do_trans(title='{IS554_C12E5_7_10oC}',pos='FT', uamps=3, thickness=1)
        
        do_trans(title='{IS555_C12E5_8_10oC}',pos='GT', uamps=3, thickness=1)
        
        do_trans(title='{IS556_C12E5_9_10oC}',pos='HT', uamps=3, thickness=1)
  

# trans bottom 10C, change top to 25C
    g.cset(Julabo1_SP=25)
    
    for i in range(1):
        do_trans(title='{IS543_DDAB7_10oC}',pos='AB', uamps=3, thickness=1)
        
        do_trans(title='{IS544_DDAB8_10oC}',pos='BB', uamps=3, thickness=1)
        
        do_trans(title='{IS545_DDAB9_10oC}',pos='CB', uamps=3, thickness=1)

        do_trans(title='{IS518s1_10oC}',pos='DB', uamps=3, thickness=2)
        
        do_trans(title='{IS528s1_10oC}',pos='EB', uamps=3, thickness=2)
        
        do_trans(title='{IS544s1_10oC}',pos='FB', uamps=3, thickness=2)        

        do_trans(title='{IS548s1_10oC}',pos='GB', uamps=3, thickness=2)        
        
        do_trans(title='{IS551s1_10oC}',pos='HB', uamps=3, thickness=2)
        
        do_trans(title='{IS553s1_10oC}',pos='IB', uamps=3, thickness=2)
        
        do_trans(title='{IS555s1_10oC}',pos='JB', uamps=3, thickness=2)        
        

# sans bottom at 10C
    for i in range(1):
        do_sans(title='{IS543_DDAB7_10oC}',pos='AB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS544_DDAB8_10oC}',pos='BB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS545_DDAB9_10oC}',pos='CB', uamps=7, thickness=1, dae='event')

        do_sans(title='{IS518s1_10oC}',pos='DB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS528s1_10oC}',pos='EB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS544s1_10oC}',pos='FB', uamps=7, thickness=2, dae='event')

        do_sans(title='{IS548s1_10oC}',pos='GB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS551s1_10oC}',pos='HB', uamps=7, thickness=2, dae='event')
       
        do_sans(title='{IS553s1_10oC}',pos='IB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS555s1_10oC}',pos='JB', uamps=7, thickness=2, dae='event')    
        
#sans top at 25C, change bottom to 25C
    g.cset(Julabo2_SP=25)
    
    for i in range(1):       
        do_sans(title='{D2O_25oC}',pos='BT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{octane_25oC}',pos='CT', uamps=14, thickness=1, dae='event')
        
        do_sans(title='{d-octane_25oC}',pos='DT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{IS553_pureAOT_25oC}',pos='ET', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS554_C12E5_7_25oC}',pos='FT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS555_C12E5_8_25oC}',pos='GT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS556_C12E5_9_25oC}',pos='HT', uamps=7, thickness=1, dae='event')

# sans bottom at 25C, change top to 40C   
    g.cset(Julabo1_SP=40)
    
    for i in range(1):
        do_sans(title='{IS543_DDAB7_25oC}',pos='AB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS544_DDAB8_25oC}',pos='BB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS545_DDAB9_25oC}',pos='CB', uamps=7, thickness=1, dae='event')

        do_sans(title='{IS518s1_25oC}',pos='DB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS528s1_25oC}',pos='EB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS544s1_25oC}',pos='FB', uamps=7, thickness=2, dae='event')

        do_sans(title='{IS548s1_25oC}',pos='GB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS551s1_25oC}',pos='HB', uamps=7, thickness=2, dae='event')
       
        do_sans(title='{IS553s1_25oC}',pos='IB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS555s1_25oC}',pos='JB', uamps=7, thickness=2, dae='event')  

# sans top at 40C, change bottom to 40C
    g.cset(Julabo2_SP=40)
    
    for i in range(1):       
        do_sans(title='{D2O_40oC}',pos='BT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{octane_40oC}',pos='CT', uamps=14, thickness=1, dae='event')
        
        do_sans(title='{d-octane_40oC}',pos='DT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{IS553_pureAOT_40oC}',pos='ET', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS554_C12E5_7_40oC}',pos='FT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS555_C12E5_8_40oC}',pos='GT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS556_C12E5_9_40oC}',pos='HT', uamps=7, thickness=1, dae='event')    
        
        
# sans bottom at 40C, change top to 60C  
    g.cset(Julabo1_SP=60)
    
    for i in range(1):
        do_sans(title='{IS543_DDAB7_40oC}',pos='AB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS544_DDAB8_40oC}',pos='BB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS545_DDAB9_40oC}',pos='CB', uamps=7, thickness=1, dae='event')

        do_sans(title='{IS518s1_40oC}',pos='DB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS528s1_40oC}',pos='EB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS544s1_40oC}',pos='FB', uamps=7, thickness=2, dae='event')

        do_sans(title='{IS548s1_40oC}',pos='GB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS551s1_40oC}',pos='HB', uamps=7, thickness=2, dae='event')
       
        do_sans(title='{IS553s1_40oC}',pos='IB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS555s1_40oC}',pos='JB', uamps=7, thickness=2, dae='event')        
        
# sans top at 60C, change bottom to 60C
    g.cset(Julabo2_SP=60)
    
    for i in range(1):       
        do_sans(title='{D2O_60oC}',pos='BT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{octane_60oC}',pos='CT', uamps=14, thickness=1, dae='event')
        
        do_sans(title='{d-octane_60oC}',pos='DT', uamps=14, thickness=2, dae='event')
        
        do_sans(title='{IS553_pureAOT_60oC}',pos='ET', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS554_C12E5_7_60oC}',pos='FT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS555_C12E5_8_60oC}',pos='GT', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS556_C12E5_9_60oC}',pos='HT', uamps=7, thickness=1, dae='event')  
    
# sans bottom at 60C, change top to 10C
    g.cset(Julabo1_SP=10)
    
    for i in range(1):
        do_sans(title='{IS543_DDAB7_60oC}',pos='AB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS544_DDAB8_60oC}',pos='BB', uamps=7, thickness=1, dae='event')
        
        do_sans(title='{IS545_DDAB9_60oC}',pos='CB', uamps=7, thickness=1, dae='event')

        do_sans(title='{IS518s1_60oC}',pos='DB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS528s1_60oC}',pos='EB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS544s1_60oC}',pos='FB', uamps=7, thickness=2, dae='event')

        do_sans(title='{IS548s1_60oC}',pos='GB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS551s1_60oC}',pos='HB', uamps=7, thickness=2, dae='event')
       
        do_sans(title='{IS553s1_60oC}',pos='IB', uamps=7, thickness=2, dae='event')
        
        do_sans(title='{IS555s1_60oC}',pos='JB', uamps=7, thickness=2, dae='event') 
        
# change bottom to 10C, wait
    g.cset(Julabo2_SP=10)
    g.waitfor_time(30*60)