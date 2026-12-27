package com.anything.launcher.utility.extension

import androidx.fragment.app.Fragment
import com.anything.launcher.MainActivity

inline val Fragment.mainActivity: MainActivity
    get() = requireActivity() as MainActivity
