package com.artcraft.launcher.utility.extension

import androidx.fragment.app.Fragment
import com.artcraft.launcher.MainActivity

inline val Fragment.mainActivity: MainActivity
    get() = requireActivity() as MainActivity
