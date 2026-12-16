// Compiled contract for the libslvs binding. All sizes and offsets come from
// the compiler that sees the real slvs.h. No local copy of a solver struct.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <slvs.h>

#include <cstddef>
#include <cstdint>

namespace {

struct Field {
    const char* name;
    std::size_t offset;
    std::size_t size;
};

#define MEMBER(record, name) {#name, offsetof(record, name), sizeof(record::name)}

template<class Record, std::size_t N>
bool describe(PyObject* module, const char* name, const Field (&fields)[N])
{
    PyObject* members = PyDict_New();
    if (!members) {
        return false;
    }
    for (const auto& field : fields) {
        PyObject* pair = Py_BuildValue("(nn)", static_cast<Py_ssize_t>(field.offset),
                                      static_cast<Py_ssize_t>(field.size));
        if (!pair || PyDict_SetItemString(members, field.name, pair) < 0) {
            Py_XDECREF(pair);
            Py_DECREF(members);
            return false;
        }
        Py_DECREF(pair);
    }
    PyObject* layout = Py_BuildValue("(nnN)", static_cast<Py_ssize_t>(sizeof(Record)),
                                     static_cast<Py_ssize_t>(alignof(Record)), members);
    if (!layout) {
        return false;
    }
    const int added = PyModule_AddObjectRef(module, name, layout);
    Py_DECREF(layout);
    return added == 0;
}

bool describeRecords(PyObject* module)
{
    using P = Slvs_Param;
    using E = Slvs_Entity;
    using C = Slvs_Constraint;
    using S = Slvs_System;
    return describe<P>(module, "Slvs_Param", {
        MEMBER(P, h), MEMBER(P, group), MEMBER(P, val)
    }) && describe<E>(module, "Slvs_Entity", {
        MEMBER(E, h), MEMBER(E, group), MEMBER(E, type), MEMBER(E, wrkpl),
        MEMBER(E, point), MEMBER(E, normal), MEMBER(E, distance), MEMBER(E, param)
    }) && describe<C>(module, "Slvs_Constraint", {
        MEMBER(C, h), MEMBER(C, group), MEMBER(C, type), MEMBER(C, wrkpl),
        MEMBER(C, valA), MEMBER(C, ptA), MEMBER(C, ptB), MEMBER(C, entityA),
        MEMBER(C, entityB), MEMBER(C, entityC), MEMBER(C, entityD),
        MEMBER(C, other), MEMBER(C, other2)
    }) && describe<S>(module, "Slvs_System", {
        MEMBER(S, param), MEMBER(S, params), MEMBER(S, entity), MEMBER(S, entities),
        MEMBER(S, constraint), MEMBER(S, constraints), MEMBER(S, dragged),
        MEMBER(S, ndragged), MEMBER(S, calculateFaileds), MEMBER(S, failed),
        MEMBER(S, faileds), MEMBER(S, dof), MEMBER(S, result)
    });
}

#undef MEMBER

PyModuleDef definition = {
    PyModuleDef_HEAD_INIT, "_slvs_abi",
    "C++ size, alignment and field offsets for the linked SolveSpace library.",
    0, nullptr, nullptr, nullptr, nullptr, nullptr
};

} // namespace

PyMODINIT_FUNC PyInit__slvs_abi()
{
    PyObject* module = PyModule_Create(&definition);
    if (!module) {
        return nullptr;
    }
    // Compare the resolved entry point with the ctypes function in the same
    // process. This catches e.g. another libslvs already found via @rpath.
    PyObject* address = PyLong_FromUnsignedLongLong(reinterpret_cast<std::uintptr_t>(&Slvs_Solve));
    if (!address || PyModule_AddObjectRef(module, "solve_address", address) < 0 ||
        !describeRecords(module)) {
        Py_XDECREF(address);
        Py_DECREF(module);
        return nullptr;
    }
    Py_DECREF(address);
    return module;
}
